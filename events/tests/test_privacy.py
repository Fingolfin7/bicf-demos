"""Privacy notice, consent snapshot, stale form checks and sensitive sheet access.
All data is synthetic. Accounts have no usable password and sign in with force_login."""

import csv
import io
import re
import uuid
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.core import signing
from django.test import TestCase, override_settings
from django.urls import reverse

from events import privacy, services
from events.models import Answer, Event, FormField, Registration

from .helpers import TEST_SETTINGS, make_event, signup

SETTINGS = dict(TEST_SETTINGS, STAGING=False)
DAYS = 30


def organizer(username):
    user = User.objects.create_user(username)
    user.user_permissions.add(Permission.objects.get(codename="view_attendees"))
    return user


class NoticeMixin:
    """Fixes the retention period so the wording is predictable. The real
    ``staging.retention.registration_days`` is exercised in ``RetentionIntegrationTests``."""

    def setUp(self):
        patcher = mock.patch.object(privacy, "retention_days", return_value=DAYS)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def load(self, event):
        """Open the form like a browser and return its signed notice token."""
        response = self.client.get(reverse("events:signup", args=[event.slug]))
        self.assertEqual(response.status_code, 200)
        return response.context["notice_token"]

    def data(self, slot, token, **extra):
        data = {"slot": str(slot.key), "name": "Ann Example", "email": "ann@example.test", "phone": "",
                "notes": "", "consent": "on", "submission_key": str(uuid.uuid4()), "website": "",
                privacy.TOKEN_FIELD: token}
        data.update(extra)
        return data

    def post(self, event, slot, token, **extra):
        return self.client.post(reverse("events:signup", args=[event.slug]), self.data(slot, token, **extra))


def consent_input(html):
    match = re.search(r'<input[^>]*name="consent"[^>]*>', html)
    assert match, "consent checkbox missing"
    return match.group(0)


# ---------------------------------------------------------------- notice content


@override_settings(**SETTINGS)
class NoticeContentTests(NoticeMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.event, self.slot = make_event(capacity=5)
        self.url = reverse("events:signup", args=[self.event.slug])

    def test_form_shows_short_notice_beside_unchecked_box(self):
        response = self.client.get(self.url)
        html = response.content.decode()
        notice = response.context["notice"]
        for line in notice.paragraphs:
            self.assertContains(response, line)
        box = consent_input(html)
        self.assertIn('type="checkbox"', box)
        self.assertIn("required", box)
        self.assertNotIn("checked", box)
        self.assertNotIn("tabindex", box)
        self.assertIn('aria-describedby="privacy-notice"', box)
        self.assertContains(response, 'id="privacy-notice"')
        self.assertContains(response, privacy.CONSENT_WORDING)
        # The privacy link sits right after the checkbox label.
        self.assertRegex(html, r'</label>\s*<a class="signup__privacy-link" href="/privacy/">Privacy page</a>')
        self.assertContains(response, f'name="{privacy.TOKEN_FIELD}"')

    def test_wording_covers_test_use_audience_purpose_retention_and_requests(self):
        text = privacy.current_notice(self.event).text
        self.assertIn("Draft notice for testing", text)
        self.assertIn("fictional details only", text)
        self.assertIn("to organize this event and contact you about it", text)
        self.assertIn("authorized event organizers", text)
        self.assertIn("services that host this website", text)
        self.assertIn(f"{DAYS} days after the event ends", text)
        self.assertIn("No real email is sent", text)
        self.assertIn("does not delete your details", text)
        self.assertIn("privacy page", text)
        self.assertIn("optional", text)
        for copy in (text, privacy.CONSENT_WORDING, privacy.STALE_MESSAGE):
            self.assertNotIn(";", copy)
        for word in ("GDPR", "controller", "processor", "lawful basis"):
            self.assertNotIn(word, text)

    def test_standalone_custom_purpose_and_sensitive_audience(self):
        Event.objects.filter(pk=self.event.pk).update(
            standalone=True, sensitive=True, privacy_purpose="to plan the picnic rota.")
        self.event.refresh_from_db()
        text = privacy.current_notice(self.event).text
        self.assertIn("We use your answers to plan the picnic rota.", text)
        self.assertNotIn("rota..", text)
        self.assertIn("after responses close", text)
        self.assertIn("organizers assigned to this sheet", text)
        self.assertNotIn("authorized event organizers", text)

    def test_version_changes_with_sheet_questions_and_purpose(self):
        first = privacy.current_notice(self.event).version
        self.assertEqual(first, privacy.current_notice(self.event).version)
        self.assertTrue(first.startswith(privacy.NOTICE_SCHEMA + "-"))
        self.assertLessEqual(len(first), 40)
        question = FormField.objects.create(event=self.event, label="Team", kind="text")
        second = privacy.current_notice(self.event).version
        self.assertNotEqual(first, second)
        FormField.objects.filter(pk=question.pk).update(required=True)
        third = privacy.current_notice(self.event).version
        self.assertNotEqual(second, third)
        FormField.objects.filter(pk=question.pk).update(is_active=False)
        self.assertEqual(first, privacy.current_notice(self.event).version)  # inactive is not asked
        Event.objects.filter(pk=self.event.pk).update(privacy_purpose="to plan seating")
        self.event.refresh_from_db()
        self.assertNotEqual(first, privacy.current_notice(self.event).version)
        other, _ = make_event(slug="other")
        self.assertNotEqual(privacy.current_notice(other).version, first)

    def test_token_holds_no_personal_data(self):
        token = self.load(self.event)
        data = signing.loads(token, salt=privacy.TOKEN_SALT)
        self.assertEqual(set(data), {"e", "v"})
        self.assertEqual(data, {"e": self.event.pk, "v": privacy.current_notice(self.event).version})

    def test_closed_sheet_shows_no_form_or_notice(self):
        Event.objects.filter(pk=self.event.pk).update(status=Event.Status.CANCELED)
        response = self.client.get(self.url)
        self.assertNotContains(response, 'name="consent"')
        self.assertNotContains(response, privacy.TOKEN_FIELD)


# ---------------------------------------------------------------- snapshot and stale forms


@override_settings(**SETTINGS)
class ConsentSnapshotTests(NoticeMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.event, self.slot = make_event(capacity=5)
        self.question = FormField.objects.create(event=self.event, label="Team colour", kind="text")

    def assertNothingSaved(self):
        self.assertFalse(Registration.objects.exists())
        self.assertFalse(Answer.objects.exists())

    def test_signup_stores_exact_notice_and_wording(self):
        token = self.load(self.event)
        response = self.post(self.event, self.slot, token)
        self.assertEqual(response.status_code, 302)
        reg = Registration.objects.get()
        notice = privacy.current_notice(self.event)
        self.assertTrue(reg.consent)
        self.assertIsNotNone(reg.consent_at)
        self.assertEqual(reg.consent_wording, privacy.CONSENT_WORDING)
        self.assertEqual(reg.notice_version, notice.version)
        self.assertEqual(reg.notice_text, notice.text)
        self.assertEqual(reg.answers.count(), 1)
        # Later edits never rewrite what the person agreed to.
        Event.objects.filter(pk=self.event.pk).update(privacy_purpose="to plan seating")
        reg.refresh_from_db()
        self.assertEqual(reg.notice_text, notice.text)

    def test_receipt_shows_agreed_notice_and_how_to_ask(self):
        token = self.load(self.event)
        page = self.client.get(self.post(self.event, self.slot, token)["Location"])
        self.assertContains(page, "The privacy notice you agreed to")
        self.assertContains(page, "<summary>")
        self.assertContains(page, privacy.CONSENT_WORDING)
        self.assertContains(page, "Canceling your place does not delete your details")
        self.assertContains(page, 'href="/privacy/"')
        self.assertNotContains(page, "ann@example.test")

    def assertStale(self, response):
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, privacy.STALE_MESSAGE, status_code=400)
        self.assertNotIn("checked", consent_input(response.content.decode()))  # must agree again
        fresh = response.context["notice_token"]
        self.assertTrue(privacy.token_matches(fresh, self.event, privacy.current_notice(self.event)))
        self.assertNothingSaved()
        return fresh

    def test_missing_token_rejected(self):
        response = self.client.post(reverse("events:signup", args=[self.event.slug]),
                                     self.data(self.slot, "", **{privacy.TOKEN_FIELD: ""}))
        self.assertStale(response)

    def test_tampered_or_other_sheet_token_rejected(self):
        token = self.load(self.event)
        self.assertStale(self.post(self.event, self.slot, token[:-2] + "xx"))
        forged = signing.dumps({"e": self.event.pk, "v": "draft1-forged"}, salt="other.salt")
        self.assertStale(self.post(self.event, self.slot, forged))
        other, _ = make_event(slug="other-sheet")
        self.assertStale(self.post(self.event, self.slot, self.load(other)))

    def test_expired_token_rejected(self):
        with mock.patch("django.core.signing.time.time", return_value=1000000000):
            token = privacy.make_token(self.event, privacy.current_notice(self.event))
        self.assertStale(self.post(self.event, self.slot, token))

    def test_changed_question_rejected_then_reload_works(self):
        token = self.load(self.event)
        FormField.objects.filter(pk=self.question.pk).update(label="Team name")
        fresh = self.assertStale(self.post(self.event, self.slot, token))
        response = self.post(self.event, self.slot, fresh)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Registration.objects.get().answers.get().label, "Team name")

    def test_added_question_and_purpose_change_rejected(self):
        token = self.load(self.event)
        FormField.objects.create(event=self.event, label="Shirt size", kind="text", position=2)
        self.assertStale(self.post(self.event, self.slot, token))
        token = self.load(self.event)
        Event.objects.filter(pk=self.event.pk).update(privacy_purpose="to plan seating")
        self.event.refresh_from_db()
        self.assertStale(self.post(self.event, self.slot, token))

    def test_service_rechecks_version_under_lock(self):
        seen = privacy.current_notice(self.event).version
        FormField.objects.filter(pk=self.question.pk).update(required=True)  # edited meanwhile
        with self.assertRaises(services.StaleNotice):
            signup(self.event, self.slot, notice_version=seen)
        self.assertNothingSaved()

    def test_view_handles_race_with_stale_message(self):
        token = self.load(self.event)
        real = privacy.current_notice
        calls = {"n": 0}

        def changes_during_request(event, questions=None):
            calls["n"] += 1
            notice = real(event, questions)
            if calls["n"] == 2:  # the check inside the transaction sees a newer sheet
                return privacy.Notice(notice.paragraphs, notice.consent_wording, notice.version + "x")
            return notice

        with mock.patch.object(privacy, "current_notice", side_effect=changes_during_request):
            response = self.post(self.event, self.slot, token)
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, privacy.STALE_MESSAGE, status_code=400)
        self.assertNotIn("checked", consent_input(response.content.decode()))
        self.assertNothingSaved()

    def test_internal_signup_records_current_notice(self):
        reg = signup(self.event, self.slot).registration
        notice = privacy.current_notice(self.event)
        self.assertEqual((reg.notice_version, reg.notice_text, reg.consent_wording),
                         (notice.version, notice.text, notice.consent_wording))

    def test_consent_still_required(self):
        token = self.load(self.event)
        response = self.post(self.event, self.slot, token, consent="")
        self.assertEqual(response.status_code, 400)
        self.assertNothingSaved()


@override_settings(**SETTINGS)
class RetentionIntegrationTests(TestCase):
    """Uses the real retention helper, including the per-sheet override."""

    def test_override_appears_in_notice(self):
        from staging.retention import registration_days

        event, _ = make_event(retention_days=45)
        self.assertEqual(registration_days(event), 45)
        self.assertIn("45 days after the event ends", privacy.current_notice(event).text)


# ---------------------------------------------------------------- sensitive sheets


@override_settings(**SETTINGS)
class SensitiveAccessTests(TestCase):
    def setUp(self):
        self.sheet, slot = make_event(slug="care-team", capacity=5, sensitive=True)
        signup(self.sheet, slot, name="Synthetic Person", email="synthetic@example.test")
        self.open_sheet, open_slot = make_event(slug="picnic", capacity=5)
        signup(self.open_sheet, open_slot, name="Picnic Person", email="picnic@example.test")
        self.organizer = organizer("organizer")

    def urls(self, event):
        return [reverse("events:organizer_event", args=[event.slug])] + [
            reverse("events:organizer_export", args=[event.slug, fmt]) for fmt in ("csv", "xlsx")]

    def listed(self, user):
        self.client.force_login(user)
        return list(self.client.get(reverse("events:organizer_events")).context["events"])

    def assertHidden(self, user, event):
        self.assertNotIn(event, self.listed(user))
        for url in self.urls(event):
            response = self.client.get(url)
            self.assertIn(response.status_code, (403, 404))
            self.assertNotIn(b"Synthetic Person", response.content)
            self.assertNotIn(b"synthetic@example.test", response.content)

    def assertVisible(self, user, event):
        self.assertIn(event, self.listed(user))
        for url in self.urls(event):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_unassigned_sensitive_sheet_is_not_shared_with_all_organizers(self):
        self.assertHidden(self.organizer, self.sheet)
        self.assertVisible(self.organizer, self.open_sheet)  # unchanged for ordinary sheets

    def test_assigned_organizer_with_permission_sees_it(self):
        self.sheet.organizers.add(self.organizer)
        self.assertVisible(self.organizer, self.sheet)
        csv_text = self.client.get(self.urls(self.sheet)[1]).content.decode("utf-8-sig")
        self.assertIn("Synthetic Person", [row[2] for row in csv.reader(io.StringIO(csv_text))])

    def test_other_organizers_stay_out_once_someone_is_assigned(self):
        assigned = organizer("assigned")
        self.sheet.organizers.add(assigned)
        self.assertHidden(self.organizer, self.sheet)

    def test_assignment_without_permission_is_not_enough(self):
        plain = User.objects.create_user("plain")
        self.sheet.organizers.add(plain)
        self.client.force_login(plain)
        for url in self.urls(self.sheet):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertFalse(privacy.can_view_attendees(plain, self.sheet))

    def test_superuser_sees_it(self):
        admin = User.objects.create_superuser("root", "root@example.test")
        self.assertFalse(admin.has_usable_password())
        self.assertVisible(admin, self.sheet)

    def test_inactive_or_anonymous_never_allowed(self):
        from django.contrib.auth.models import AnonymousUser

        self.sheet.organizers.add(self.organizer)
        self.organizer.is_active = False
        self.organizer.save()
        self.assertFalse(privacy.can_view_attendees(self.organizer, self.sheet))
        self.assertFalse(privacy.can_view_attendees(AnonymousUser(), self.sheet))

    def test_failed_email_count_excludes_hidden_sheet(self):
        from events.models import Notification

        Notification.objects.filter(event=self.sheet).update(status=Notification.Status.FAILED)
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(reverse("events:organizer_events")).context["failed"], 0)


# ---------------------------------------------------------------- other pages


@override_settings(**SETTINGS)
class BuilderPrivacyFieldTests(TestCase):
    def test_editor_shows_privacy_fields_and_sensitive_warning(self):
        admin = User.objects.create_superuser("root", "root@example.test")
        self.client.force_login(admin)
        response = self.client.get(reverse("signup_sheets_add"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="privacy_purpose"')
        self.assertContains(response, 'name="sensitive"')
        self.assertContains(response, "Sensitive sheets are for testing only.")
        self.assertContains(response, "Use made-up data only")
        self.assertContains(response, "leadership approval")
        self.assertContains(response, "If nobody is assigned, only site administrators can.")


@override_settings(**dict(TEST_SETTINGS, STAGING=True))
class PublicPrivacyLinkTests(TestCase):
    def test_request_access_explains_details_and_links_privacy(self):
        response = self.client.get("/request-access/")
        self.assertContains(response, "About your details")
        self.assertContains(response, "Only site administrators see your request")
        self.assertContains(response, 'aria-describedby="request-privacy"')
        self.assertRegex(response.content.decode(), r'<a href="[^"]*privacy[^"]*">privacy page</a>')

    def test_disabled_contact_and_prayer_forms_link_privacy(self):
        from church.tests.utils import make_site_tree

        make_site_tree()
        for path in ("/contact/", "/prayer-box/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertContains(response, "This form is closed during testing")
                self.assertRegex(response.content.decode(), r'<a href="[^"]*privacy[^"]*">privacy page</a>')
