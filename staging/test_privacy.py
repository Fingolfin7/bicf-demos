import json
import secrets
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import signing
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from church.models import ContactMessage, PrayerRequest
from events.models import Answer, Notification, Registration
from events.tests.helpers import TEST_SETTINGS, make_event

from . import accounts, privacy
from .models import PendingRequest, PrivacyLog

User = get_user_model()
URL = "/staff/privacy/"
EMAIL = "ann@example.test"
S = Notification.Status


def secret():
    return "t-" + secrets.token_urlsafe(18)


def booking(email=EMAIL, *, days=-10, status=Registration.Status.CONFIRMED, outbox=S.SENT, name="Ann"):
    """A synthetic booking with one answer and one email record. Past event and sent email by default."""
    event, slot = make_event(slug="e-" + uuid.uuid4().hex[:10], days=days, title=f"Supper {uuid.uuid4().hex[:6]}")
    reg = Registration.objects.create(
        event=event, slot=slot, name=name, email=email, phone="+420 000 000", notes="Sitting with Bob",
        consent=True, consent_at=timezone.now(), status=status, submission_key=uuid.uuid4(),
        consent_wording="I agree to the privacy notice", notice_version="2026-1", notice_text="We keep bookings briefly.")
    Answer.objects.create(registration=reg, field_key=uuid.uuid4(), label="Diet", kind="text", value="No nuts")
    Notification.objects.create(event=event, registration=reg, kind=Notification.Kind.CONFIRMATION, to_email=email,
                                dedup_key=f"confirmation:{reg.pk}", status=outbox,
                                provider_message_id="provider-internal-42", last_error="internal-trace")
    return reg


@override_settings(STAGING=True, PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"], **TEST_SETTINGS)
class PrivacyDeskTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.test", secret())
        self.client.force_login(self.admin)

    def post(self, step, email=EMAIL, client=None, **data):
        return (client or self.client).post(URL, {"step": step, "email": email, **data})

    def review(self, *categories, email=EMAIL):
        response = self.post("review", email, category=list(categories), identity_checked="yes")
        self.assertEqual(response.status_code, 200)
        return response

    def erase(self, proof, *categories, email=EMAIL, client=None, **extra):
        data = {"category": list(categories), "identity_checked": "yes", "proof": proof, "final_confirm": "yes"}
        return self.post("erase", email, client=client, **{**data, **extra})

    def assertNoErasure(self):
        self.assertFalse(PrivacyLog.objects.filter(action="erase").exists())

    # ------------------------------------------------------------ access

    def test_only_active_superusers_reach_any_step(self):
        reg = booking()
        proof = self.review("registrations").context["proof"]
        anon = Client()
        self.assertRedirects(anon.get(URL), "/review/?next=/staff/privacy/", fetch_redirect_response=False)
        self.assertEqual(self.erase(proof, "registrations", client=anon).status_code, 302)
        staff = User.objects.create_user("helper", "helper@example.test", secret(), is_staff=True)
        staff.user_permissions.add(*Permission.objects.all())
        helper = Client()
        helper.force_login(staff)
        self.assertEqual(helper.get(URL).status_code, 403)
        for step in ("search", "export", "review", "erase"):
            response = self.post(step, client=helper, category=["registrations"], identity_checked="yes",
                                 proof=proof, final_confirm="yes")
            self.assertEqual(response.status_code, 403, step)
            self.assertNotContains(response, EMAIL, status_code=403)
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())
        self.assertFalse(PrivacyLog.objects.exists())
        self.assertEqual(self.client.put(URL).status_code, 405)

    def test_get_never_shows_or_changes_records_and_nothing_is_cached(self):
        reg = booking()
        proof = self.review("registrations").context["proof"]
        response = self.client.get(URL, {"step": "erase", "email": EMAIL, "category": "registrations",
                                         "proof": proof, "identity_checked": "yes", "final_confirm": "yes"})
        self.assertContains(response, "Privacy requests")
        self.assertContains(response, 'href="/staff/retention/"')
        self.assertNotContains(response, reg.event.title)
        self.assertNotContains(response, 'value="ann@example.test"')
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())
        self.assertIn("no-store", self.post("search")["Cache-Control"])

    def test_csrf_is_required(self):
        reg = booking()
        proof = self.review("registrations").context["proof"]
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(self.erase(proof, "registrations", client=strict).status_code, 403)
        self.assertEqual(self.post("export", client=strict, identity_checked="yes").status_code, 403)
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())
        self.assertFalse(PrivacyLog.objects.exists())

    # ------------------------------------------------------------ search

    def test_search_matches_the_exact_address_only(self):
        mine = booking()
        booking("joann@example.test")
        booking("ann@example.test.org")
        ContactMessage.objects.create(name="Ann", email="Ann@Example.TEST", topic="Hello", message="Hi")
        ContactMessage.objects.create(name="Jo", email="jo.ann@example.test", topic="Other", message="x")
        PrayerRequest.objects.create(request="Anonymous", email="")
        with self.assertNoLogs(level="INFO"):
            response = self.post("search", "  ANN@example.test ")
        found = response.context["found"]
        self.assertEqual([r.pk for r in found["registrations"]], [mine.pk])
        self.assertEqual([m.topic for m in found["contact_messages"]], ["Hello"])
        self.assertEqual(found["prayer_requests"], [])
        for pattern in ("%@example.test", "_nn@example.test"):
            found = self.post("search", pattern).context["found"]
            self.assertFalse(any(found.values()), pattern)
        for partial in ("ann", "example.test", "@example.test", ""):
            response = self.post("search", partial)
            self.assertContains(response, "Enter one full email address")
            self.assertIsNone(response.context.get("found"))

    def test_shared_address_and_blocked_rows_are_explained(self):
        booking(name="Ann")
        booking(name="Andrew")
        response = self.post("search")
        self.assertContains(response, "2 different names")
        self.assertContains(response, "Check who is asking")
        self.assertContains(response, "offline copies")
        self.assertContains(response, "mention other people")

    # ------------------------------------------------------------ export

    def test_export_requires_identity_check_and_is_minimal(self):
        reg = booking()
        ContactMessage.objects.create(name="Ann", email=EMAIL, topic="Visit", message="See you Sunday")
        PrayerRequest.objects.create(name="Ann", email=EMAIL, request="For my exams")
        owner = User.objects.create_user("ann-account", EMAIL, secret())
        response = self.post("export")
        self.assertContains(response, "Confirm you have verified")
        self.assertFalse(PrivacyLog.objects.exists())

        with self.assertNoLogs(level="INFO"):
            response = self.post("export", identity_checked="yes")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="privacy-export.json"')
        self.assertIn("no-store", response["Cache-Control"])
        body = response.content.decode()
        data = json.loads(body)
        item = data["event_bookings"][0]
        self.assertEqual(item["answers"], [{"question": "Diet", "answer": "No nuts"}])
        self.assertEqual((item["consent_wording"], item["privacy_notice_version"], item["privacy_notice_text"]),
                         ("I agree to the privacy notice", "2026-1", "We keep bookings briefly."))
        self.assertEqual(item["emails"][0]["type"], "Registration confirmed")
        self.assertEqual(data["contact_messages"][0]["message"], "See you Sunday")
        self.assertEqual(data["prayer_requests"][0]["request"], "For my exams")
        self.assertEqual(data["accounts"][0]["username"], "ann-account")
        for leaked in (str(reg.public_id), str(reg.submission_key), "provider-internal", "internal-trace",
                       "confirmation:", owner.password, "password", "session", "root@example.test"):
            self.assertNotIn(leaked, body)

        log = PrivacyLog.objects.get()
        self.assertEqual((log.action, log.actor_id), ("export", self.admin.pk))
        self.assertEqual(log.counts["registrations"], 1)
        self.assertEqual(log.counts["accounts"], 1)
        self.assertNotIn("@", json.dumps(log.counts))
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())
        owner.refresh_from_db()
        self.assertTrue(owner.is_active)

    # ------------------------------------------------------------ erase

    def test_erases_only_the_reviewed_categories(self):
        reg = booking()
        other = booking("bob@example.test")
        message = ContactMessage.objects.create(name="Ann", email=EMAIL, topic="Visit", message="Hi")
        prayer = PrayerRequest.objects.create(name="Ann", email=EMAIL, request="Please pray")
        owner = User.objects.create_user("ann-account", EMAIL, secret())
        password = owner.password

        response = self.review("registrations", "prayer_requests")
        self.assertContains(response, "Erase permanently")
        self.assertEqual(response.context["counts"],
                         {"registrations": 1, "answers": 1, "notifications": 1, "prayer_requests": 1})
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())  # review alone changes nothing

        response = self.erase(response.context["proof"], "registrations", "prayer_requests")
        self.assertContains(response, "Erased.")
        self.assertFalse(Registration.objects.filter(pk=reg.pk).exists())
        self.assertFalse(Answer.objects.filter(registration_id=reg.pk).exists())
        self.assertFalse(Notification.objects.filter(registration_id=reg.pk).exists())
        self.assertFalse(PrayerRequest.objects.filter(pk=prayer.pk).exists())
        self.assertTrue(ContactMessage.objects.filter(pk=message.pk).exists())
        self.assertTrue(Registration.objects.filter(pk=other.pk).exists())
        self.assertEqual(Answer.objects.filter(registration=other).count(), 1)
        self.assertEqual(Notification.objects.filter(registration=other).count(), 1)
        owner.refresh_from_db()
        self.assertEqual((owner.is_active, owner.password), (True, password))
        log = PrivacyLog.objects.get(action="erase")
        self.assertEqual(log.actor_id, self.admin.pk)
        self.assertEqual(log.counts, {"registrations": 1, "answers": 1, "notifications": 1, "prayer_requests": 1})

    def test_identity_and_final_confirmation_are_both_required(self):
        reg = booking()
        response = self.post("review", category=["registrations"])
        self.assertContains(response, "Confirm you have verified")
        self.assertIsNone(response.context.get("proof"))
        proof = self.review("registrations").context["proof"]
        self.erase(proof, "registrations", final_confirm="")
        self.erase(proof, "registrations", identity_checked="")
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())
        self.assertNoErasure()

    def test_bad_expired_or_mismatched_proof_erases_nothing(self):
        reg = booking()
        booking("bob@example.test")
        proof = self.review("registrations").context["proof"]
        forged = signing.dumps({"u": self.admin.pk, "c": ["registrations"]}, salt="something-else")
        for bad in ("", "nonsense", forged, proof + "x"):
            self.assertContains(self.erase(bad, "registrations"), "Nothing was erased")
        other_admin = User.objects.create_superuser("root2", "root2@example.test", secret())
        other = Client()
        other.force_login(other_admin)
        self.assertContains(self.erase(proof, "registrations", client=other), "doesn&#x27;t match")
        self.assertContains(self.erase(proof, "registrations", email="bob@example.test"), "doesn&#x27;t match")
        self.assertContains(self.erase(proof, "registrations", "contact_messages"), "doesn&#x27;t match")
        with patch.object(privacy, "PROOF_AGE", -1):
            self.assertContains(self.erase(proof, "registrations"), "expired")
        self.assertEqual(Registration.objects.count(), 2)
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())
        self.assertNoErasure()

    def test_records_added_or_changed_after_review_block_the_erasure(self):
        reg = booking()
        proof = self.review("registrations", "contact_messages").context["proof"]
        late = ContactMessage.objects.create(name="Ann", email=EMAIL, topic="Late", message="Arrived after review")
        self.assertContains(self.erase(proof, "registrations", "contact_messages"), "changed since you reviewed")
        self.assertTrue(ContactMessage.objects.filter(pk=late.pk).exists())
        self.assertTrue(Registration.objects.filter(pk=reg.pk).exists())

        proof = self.review("registrations").context["proof"]
        Notification.objects.create(event=reg.event, registration=reg, kind=Notification.Kind.REMINDER,
                                    to_email=EMAIL, dedup_key=f"late:{reg.pk}", status=S.SENT)
        self.assertContains(self.erase(proof, "registrations"), "changed since you reviewed")
        self.assertEqual(Notification.objects.filter(registration=reg).count(), 2)
        self.assertNoErasure()

        proof = self.review("registrations").context["proof"]
        self.assertContains(self.erase(proof, "registrations"), "Erased.")
        self.assertContains(self.erase(proof, "registrations"), "changed since you reviewed")  # no replay
        self.assertEqual(PrivacyLog.objects.filter(action="erase").count(), 1)

    def test_live_bookings_and_emails_in_flight_are_kept(self):
        live = booking(days=5, outbox=S.SENT)
        waitlisted = booking(days=5, status=Registration.Status.WAITLISTED)
        queued = booking(outbox=S.PENDING)
        sending = booking(outbox=S.SENDING)
        canceled = booking(days=5, status=Registration.Status.CANCELED)
        past = booking()
        failed = booking(outbox=S.FAILED)

        response = self.post("search")
        self.assertContains(response, "Cancel it first")
        self.assertContains(response, "still queued or being sent")
        response = self.review("registrations")
        self.assertEqual(response.context["counts"]["registrations"], 3)
        self.assertContains(response, "These will be kept")
        self.erase(response.context["proof"], "registrations")
        remaining = set(Registration.objects.values_list("pk", flat=True))
        self.assertEqual(remaining, {live.pk, waitlisted.pk, queued.pk, sending.pk})
        self.assertFalse({canceled.pk, past.pk, failed.pk} & remaining)
        self.assertEqual(Notification.objects.filter(registration_id__in=remaining).count(), 4)

    def test_only_untouched_account_requests_are_erased_and_accounts_never(self):
        pending = accounts.create_request(EMAIL, secret())
        existing = User.objects.create_user("ann-old", EMAIL, secret())
        password = existing.password
        touched = User.objects.create_user("ann-x", EMAIL, secret(), is_active=False)
        User.objects.filter(pk=touched.pk).update(last_login=timezone.now() - timedelta(days=30))
        stale = PendingRequest.objects.create(user=touched)

        self.assertContains(self.post("search"), "The account is kept")
        response = self.review("account_requests")
        self.assertEqual(response.context["counts"], {"account_requests": 1})
        self.assertContains(self.erase(response.context["proof"], "account_requests"), "Erased.")

        self.assertFalse(User.objects.filter(pk=pending.user_id).exists())
        self.assertFalse(PendingRequest.objects.filter(pk=pending.pk).exists())
        self.assertTrue(PendingRequest.objects.filter(pk=stale.pk).exists())
        existing.refresh_from_db()
        self.assertEqual((existing.is_active, existing.password), (True, password))
        touched.refresh_from_db()
        self.assertFalse(touched.is_active)
        self.assertTrue(User.objects.filter(pk=self.admin.pk, is_superuser=True).exists())

    def test_logs_hold_no_address(self):
        booking()
        self.post("export", identity_checked="yes")
        self.erase(self.review("registrations").context["proof"], "registrations")
        for log in PrivacyLog.objects.all():
            self.assertNotIn("@", json.dumps(log.counts))
            self.assertNotIn("ann", json.dumps(log.counts))
