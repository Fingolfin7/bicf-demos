import csv
import io
import uuid
from datetime import timedelta

from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from events import privacy, tokens
from events.models import Event, Notification, Registration, Slot

from .helpers import TEST_SETTINGS, make_event, signup

R = Registration.Status


def notice_token(event):
    """Signed token for the notice the form shows right now, as a fresh GET would issue."""
    event = Event.objects.get(pk=event.pk)
    return privacy.make_token(event, privacy.current_notice(event))


def form_data(slot, **extra):
    data = {
        "slot": str(slot.key),
        "name": "Ann Example",
        "email": "ann@example.test",
        "phone": "",
        "notes": "",
        "consent": "on",
        "submission_key": str(uuid.uuid4()),
        "website": "",
        privacy.TOKEN_FIELD: notice_token(slot.event),
    }
    data.update(extra)
    return data


@override_settings(**TEST_SETTINGS)
class PublicViewTests(TestCase):
    def setUp(self):
        self.event, self.slot = make_event(capacity=1)
        self.url = reverse("events:signup", args=[self.event.slug])

    def test_url_is_signup_slug(self):
        self.assertEqual(self.url, "/signup/potluck/")
        self.assertEqual(self.event.get_absolute_url(), self.url)

    def test_get_form_no_cache_no_pii(self):
        signup(self.event, self.slot, email="secret@example.test", name="Secret Person")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotContains(response, "Secret Person")
        self.assertNotContains(response, "secret@example.test")
        self.assertContains(response, "internet connection")

    def test_successful_signup_redirects_to_confirmation(self):
        response = self.client.post(self.url, form_data(self.slot))
        self.assertEqual(response.status_code, 302)
        reg = Registration.objects.get()
        self.assertEqual(reg.status, R.CONFIRMED)
        self.assertTrue(reg.consent)
        page = self.client.get(response["Location"])
        self.assertContains(page, "You're registered")
        self.assertNotContains(page, "ann@example.test")
        self.assertIn("no-store", page["Cache-Control"])

    def test_waitlisted_is_explained(self):
        signup(self.event, self.slot, email="first@example.test")
        response = self.client.post(self.url, form_data(self.slot), follow=True)
        self.assertContains(response, "You're on the waitlist")
        self.assertContains(response, "not</strong> got a place")

    def test_double_post_same_key(self):
        data = form_data(self.slot)
        self.client.post(self.url, data)
        response = self.client.post(self.url, data, follow=True)
        self.assertEqual(Registration.objects.count(), 1)
        self.assertContains(response, "You're registered")

    def test_double_tap_before_the_first_answer_shows_the_receipt(self):
        data = form_data(self.slot)
        self.client.post(self.url, data)
        self.client.logout()  # the second tap left without the session cookie
        self.assertContains(self.client.post(self.url, data, follow=True), "/signup/cancel/")
        self.assertEqual(Registration.objects.count(), 1)

    def test_second_browser_cannot_get_someone_elses_receipt(self):
        data = form_data(self.slot)
        receipt = self.client.post(self.url, data, follow=True)
        self.assertContains(receipt, "/signup/cancel/")
        self.client.logout()
        Registration.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        other = self.client.post(self.url, data, follow=True)
        self.assertNotContains(other, "/signup/cancel/")
        self.assertNotContains(other, "You're registered")
        self.assertEqual(Registration.objects.count(), 1)

    def test_invalid_form_no_false_success(self):
        response = self.client.post(self.url, form_data(self.slot, consent=""))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Registration.objects.count(), 0)
        self.assertNotContains(response, "You're registered", status_code=400)
        # Rejected by the consent check itself, not by a missing or stale notice token.
        self.assertIn("consent", response.context["form"].errors)
        self.assertNotContains(response, privacy.STALE_MESSAGE, status_code=400)

    def test_honeypot(self):
        response = self.client.post(self.url, form_data(self.slot, website="spam"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Registration.objects.count(), 0)
        self.assertIn("website", response.context["form"].errors)
        self.assertNotContains(response, privacy.STALE_MESSAGE, status_code=400)

    def test_closed_event(self):
        Event.objects.filter(pk=self.event.pk).update(registration_closes_at=timezone.now() - timedelta(hours=1))
        response = self.client.post(self.url, form_data(self.slot))
        self.assertContains(response, "Registration for this event is closed")
        self.assertEqual(Registration.objects.count(), 0)

    def test_unpublished_404(self):
        Event.objects.filter(pk=self.event.pk).update(is_published=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_thanks_requires_valid_token(self):
        url = reverse("events:thanks", args=[self.event.slug])
        self.assertEqual(self.client.get(url + "?r=bogus").status_code, 404)

    def test_cancel_get_does_not_cancel_post_does(self):
        reg = signup(self.event, self.slot).registration
        url = reverse("events:cancel", args=[tokens.make(reg, tokens.CANCEL)])
        response = self.client.get(url)
        self.assertContains(response, "Cancel your registration?")
        reg.refresh_from_db()
        self.assertEqual(reg.status, R.CONFIRMED)
        response = self.client.post(url)
        self.assertContains(response, "Your registration is canceled")
        reg.refresh_from_db()
        self.assertEqual(reg.status, R.CANCELED)
        self.assertContains(self.client.post(url), "Nothing to cancel")

    def test_wrong_purpose_or_forged_token_404(self):
        reg = signup(self.event, self.slot).registration
        offer_token = tokens.make(reg, tokens.OFFER)
        self.assertEqual(self.client.get(reverse("events:cancel", args=[offer_token])).status_code, 404)
        forged = str(reg.public_id)
        self.assertEqual(self.client.get(reverse("events:cancel", args=[forged])).status_code, 404)

    def test_offer_accept_flow(self):
        a = signup(self.event, self.slot, email="a@example.test").registration
        b = signup(self.event, self.slot, email="b@example.test").registration
        self.client.post(reverse("events:cancel", args=[tokens.make(a, tokens.CANCEL)]))
        url = reverse("events:offer", args=[tokens.make(b, tokens.OFFER)])
        self.assertContains(self.client.get(url), "Accept my place")
        b.refresh_from_db()
        self.assertEqual(b.status, R.OFFERED)
        self.assertContains(self.client.post(url), "Your place is confirmed")
        b.refresh_from_db()
        self.assertEqual(b.status, R.CONFIRMED)

    def test_calendar_and_availability(self):
        signup(self.event, self.slot, name="Private Name")
        ics = self.client.get(reverse("events:calendar", args=[self.event.slug]))
        self.assertEqual(ics["Content-Type"], "text/calendar; charset=utf-8")
        self.assertContains(ics, "BEGIN:VEVENT")
        data = self.client.get(reverse("events:availability", args=[self.event.slug])).json()
        self.assertEqual(data["slots"][0]["remaining"], 0)
        self.assertTrue(data["slots"][0]["full"])
        self.assertNotIn("Private Name", str(data))


@override_settings(**TEST_SETTINGS)
class OrganizerViewTests(TestCase):
    def setUp(self):
        self.event, self.slot = make_event(capacity=2)
        signup(self.event, self.slot, name="=HYPERLINK(\"x\")", email="a@example.test")
        signup(self.event, self.slot, name="Bob", email="b@example.test")
        signup(self.event, self.slot, name="Cara", email="c@example.test")
        self.detail = reverse("events:organizer_event", args=[self.event.slug])
        self.user = User.objects.create_user("org")
        self.organizer = User.objects.create_user("org2")
        for account in (self.user, self.organizer):
            self.assertFalse(account.has_usable_password())
        self.organizer.user_permissions.add(Permission.objects.get(codename="view_attendees"))

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(self.detail)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_user_without_permission_forbidden(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.detail).status_code, 403)
        csv_url = reverse("events:organizer_export", args=[self.event.slug, "csv"])
        self.assertEqual(self.client.get(csv_url).status_code, 403)

    def test_organizer_sees_attendees_and_totals(self):
        Notification.objects.filter(registration__name="Bob").update(status=Notification.Status.FAILED)
        self.client.force_login(self.organizer)
        response = self.client.get(self.detail)
        self.assertContains(response, "Bob")
        self.assertContains(response, "Failed emails")
        self.assertIn("no-store", response["Cache-Control"])
        slot = response.context["slots"][0]
        self.assertEqual((slot.confirmed, slot.waitlisted, slot.remaining), (2, 1, 0))
        self.assertEqual(self.client.get(reverse("events:organizer_events")).status_code, 200)

    def test_csv_export_escapes_formulas(self):
        self.client.force_login(self.organizer)
        response = self.client.get(reverse("events:organizer_export", args=[self.event.slug, "csv"]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][0], "Slot")
        self.assertEqual(len(rows), 4)
        self.assertTrue(rows[1][2].startswith("'="))

    def test_xlsx_export(self):
        from openpyxl import load_workbook

        self.client.force_login(self.organizer)
        response = self.client.get(reverse("events:organizer_export", args=[self.event.slug, "xlsx"]))
        self.assertEqual(response.status_code, 200)
        ws = load_workbook(io.BytesIO(response.content)).active
        self.assertEqual(ws.max_row, 4)
        self.assertEqual(self.client.get(
            reverse("events:organizer_export", args=[self.event.slug, "pdf"])).status_code, 404)


@override_settings(**TEST_SETTINGS)
class AdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "admin@example.test")
        self.assertFalse(self.admin.has_usable_password())
        self.client.force_login(self.admin)
        self.event, self.slot = make_event(capacity=1)
        self.reg = signup(self.event, self.slot).registration

    def _post_event(self, **changes):
        url = reverse("admin:events_event_change", args=[self.event.pk])
        local = self.event.starts_at.astimezone(timezone.get_current_timezone())
        data = {
            "title": self.event.title, "slug": self.event.slug, "status": self.event.status,
            "is_published": "on", "starts_at_0": local.strftime("%Y-%m-%d"),
            "starts_at_1": local.strftime("%H:%M:%S"), "ends_at_0": "", "ends_at_1": "",
            "time_note": "", "location": self.event.location, "registration_closes_at_0": "",
            "registration_closes_at_1": "", "summary": self.event.summary, "intro": "",
            "description": "", "image": "",
            "slots-TOTAL_FORMS": "1", "slots-INITIAL_FORMS": "1", "slots-MIN_NUM_FORMS": "0",
            "slots-MAX_NUM_FORMS": "1000", "slots-0-id": str(self.slot.pk), "slots-0-event": str(self.event.pk),
            "slots-0-position": "0", "slots-0-label": self.slot.label, "slots-0-note": "",
            "slots-0-capacity": str(self.slot.capacity), "slots-0-waitlist_enabled": "on",
            "slots-0-is_active": "on",
        }
        data.update(changes)
        return self.client.post(url, data)

    def test_location_change_queues_notice(self):
        response = self._post_event(location="Different hall")
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context.get("errors"))
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.EVENT_CHANGED,
                                                    registration=self.reg).exists())

    def test_cannot_delete_slot_with_signups(self):
        response = self._post_event(**{"slots-0-DELETE": "on"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Slot.objects.filter(pk=self.slot.pk).exists())

    def test_reserved_slug_rejected(self):
        response = self._post_event(slug="cancel")
        self.assertEqual(response.status_code, 200)
        self.event.refresh_from_db()
        self.assertEqual(self.event.slug, "potluck")
