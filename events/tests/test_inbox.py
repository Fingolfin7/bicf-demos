import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from events import inbox, notifications, services
from events.models import Notification, Registration
from .helpers import make_event, signup

ADDRESS = "owner@example.org"
PATH = "/staff/test-email/"


@override_settings(STAGING=True, HOST=inbox.TEST_HOST, SITE_URL="https://" + inbox.TEST_HOST,
                   BICF_TEST_RECIPIENT=ADDRESS, BREVO_SENDER_EMAIL=ADDRESS, BREVO_API_KEY="mock",
                   EVENTS_SEND_ON_COMMIT=False, EVENTS_EMAIL_BACKEND=None)
class InboxTest(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("owner", email=ADDRESS)
        self.event, self.slot = make_event(is_sample=True, capacity=4)
        self.client.force_login(self.owner)
        http = patch("events.notifications.requests.post")
        self.post = http.start()
        self.addCleanup(http.stop)
        self.post.return_value.status_code = 201
        self.post.return_value.json.return_value = {"messageId": "mock-ack"}

    def test_only_owner_and_csrf(self):
        self.assertEqual(Client().get(PATH).status_code, 302)
        self.assertContains(self.client.get("/staff/"), PATH)
        self.assertContains(self.client.get(PATH), "Send me a confirmation")
        self.assertFalse(Registration.objects.exists())
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        self.assertEqual(strict.post(PATH, {"slot": self.slot.pk}).status_code, 403)
        for other in (User.objects.create_superuser("different", email="different@example.org"),
                      User.objects.create_user("staff", email=ADDRESS, is_staff=True)):
            self.client.force_login(other)
            self.assertEqual(self.client.get(PATH).status_code, 404)
            self.assertEqual(self.client.post(PATH, {"slot": self.slot.pk}).status_code, 404)
        self.assertFalse(Registration.objects.exists())

    def test_real_confirmation_only_to_owner_and_signed_cancel_in_another_browser(self):
        with self.settings(EVENTS_SEND_ON_COMMIT=True), self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(PATH, {"slot": self.slot.pk, "email": "ignored@example.org"})
        self.assertRedirects(r, PATH)
        self.assertEqual(self.post.call_count, 1)
        reg = Registration.objects.get()
        self.assertTrue(reg.inbox_test)
        self.assertTrue(reg.email.endswith("@example.test"))
        data = self.post.call_args.kwargs["json"]
        self.assertNotIn("X-Sib-Sandbox", data["headers"])
        self.assertEqual(data["to"], [{"email": ADDRESS}])
        self.assertNotIn("cc", data)
        self.assertNotIn("bcc", data)
        self.assertEqual(data["attachment"][0]["name"], "event.ics")
        link = re.search(r'https://bicf-staging.onrender.com(/signup/cancel/[^/\s]+/)', data["textContent"])
        self.assertIn('href="' + link[0] + '"', data["htmlContent"])
        visitor = Client(enforce_csrf_checks=True)
        self.assertContains(visitor.get(link[1]), "Cancel your registration?")
        reg.refresh_from_db()
        self.assertTrue(reg.is_active)
        self.assertEqual(visitor.post(link[1]).status_code, 403)
        csrf = visitor.cookies["csrftoken"].value
        self.assertContains(visitor.post(link[1], {"csrfmiddlewaretoken": csrf}), "Your registration is canceled")
        self.assertContains(visitor.post(link[1], {"csrfmiddlewaretoken": csrf}), "Nothing to cancel")
        notifications.process_outbox()
        self.assertEqual(self.post.call_count, 2)
        data = self.post.call_args.kwargs["json"]
        self.assertNotIn("X-Sib-Sandbox", data["headers"])
        self.assertEqual(data["to"], [{"email": ADDRESS}])
        self.assertIn("canceled", data["subject"])

    def test_visitor_and_reminders_stay_in_sandbox_even_with_owner_address(self):
        signup(self.event, self.slot, email=ADDRESS)
        reg = inbox.book(self.owner, self.slot.pk)
        services.enqueue(Notification.Kind.REMINDER, reg)
        Notification.objects.filter(registration=reg, kind="confirmation").update(to_email="different@example.org")
        self.assertEqual(notifications.process_outbox()["sent"], 3)
        data = [c.kwargs["json"] for c in self.post.call_args_list]
        self.assertEqual([d["to"][0]["email"] for d in data], ["signup@example.test", ADDRESS, "signup@example.test"])
        for d in (data[0], data[2]):
            self.assertEqual(d["headers"]["X-Sib-Sandbox"], "drop")
            self.assertIn("sandbox-preview", d["textContent"])

    def test_fail_closed_when_disabled_or_address_changes(self):
        inbox.book(self.owner, self.slot.pk)
        for cfg in ({"BICF_TEST_RECIPIENT": ""}, {"STAGING": False}, {"HOST": "other.invalid"},
                    {"BICF_TEST_RECIPIENT": "another@example.org"}, {"BREVO_SENDER_EMAIL": "other@example.org"},
                    {"SITE_URL": "https://other.invalid"}, {"BREVO_API_KEY": ""}):
            with self.settings(**cfg):
                self.assertFalse(inbox.allowed(self.owner))
        with self.settings(BICF_TEST_RECIPIENT="different@example.org"):
            self.assertEqual(notifications.process_outbox()["failed"], 1)
        self.post.assert_not_called()

    def test_no_duplicate_or_non_sample_bookings(self):
        other, slot = make_event(slug="another")
        with self.assertRaises(services.RegistrationError):
            inbox.book(self.owner, slot.pk)
        inbox.book(self.owner, self.slot.pk)
        with self.assertRaises(services.RegistrationError):
            inbox.book(self.owner, self.slot.pk)
        self.assertEqual(Registration.objects.count(), 1)
