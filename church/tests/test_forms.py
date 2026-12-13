from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.test import TestCase, override_settings

from church.models import ContactMessage, PrayerRequest

from .utils import make_site_tree

VALID_CONTACT = {"name": "Ana", "email": "ana@example.com", "topic": "Something else",
                 "message": "Hello!", "consent": "on", "website": ""}


def record_notification(kind, entry):
    record_notification.calls.append((kind, entry.pk))


record_notification.calls = []


def failing_notifier(kind, entry):
    raise RuntimeError("mail service down")


class ContactFormTests(TestCase):
    def setUp(self):
        make_site_tree()
        record_notification.calls = []

    def test_get_renders_form_without_demo_note(self):
        r = self.client.get("/contact/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'name="csrfmiddlewaretoken"')
        self.assertContains(r, "Send message")
        self.assertNotContains(r, "nothing was actually sent")
        self.assertNotContains(r, "Message received")
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))

    def test_meet_topic_preselected(self):
        r = self.client.get("/contact/?topic=meet")
        self.assertContains(r, 'value="Please meet me outside and show me in" selected')

    def test_invalid_post_shows_errors_and_saves_nothing(self):
        r = self.client.post("/contact/", {**VALID_CONTACT, "email": "nope", "consent": ""})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'aria-invalid="true"')
        self.assertContains(r, 'id="bf-contact-email-err" data-default="Enter an email address like name@example.com.">')
        self.assertContains(r, "Some fields need attention.")
        self.assertNotContains(r, "Message received")
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_honeypot_is_rejected_honestly(self):
        r = self.client.post("/contact/", {**VALID_CONTACT, "website": "http://spam"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "This form could not be sent.")
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_valid_post_saves_then_confirms(self):
        r = self.client.post("/contact/", VALID_CONTACT)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ContactMessage.objects.count(), 1)
        msg = ContactMessage.objects.get()
        self.assertEqual((msg.name, msg.email, msg.topic), ("Ana", "ana@example.com", "Something else"))
        r = self.client.get(r.headers["Location"])
        self.assertContains(r, "Message received")
        self.assertNotContains(r, "<form")

    def test_success_cannot_be_faked(self):
        r = self.client.get("/contact/?sent=forged")
        self.assertNotContains(r, "Message received")

    def test_success_token_is_page_specific(self):
        r = self.client.post("/contact/", VALID_CONTACT)
        token = parse_qs(urlparse(r.headers["Location"]).query)["sent"][0]
        r = self.client.get(f"/prayer-box/?sent={token}")
        self.assertNotContains(r, "We’ll be praying")

    @override_settings(CHURCH_FORM_NOTIFIER="church.tests.test_forms.record_notification")
    def test_notifier_runs_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/contact/", VALID_CONTACT)
        self.assertEqual(record_notification.calls, [("contact", ContactMessage.objects.get().pk)])

    @override_settings(CHURCH_FORM_NOTIFIER="church.tests.test_forms.failing_notifier")
    def test_failed_notification_keeps_the_message(self):
        with mock.patch("church.forms.logger") as log, self.captureOnCommitCallbacks(execute=True):
            r = self.client.post("/contact/", VALID_CONTACT)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ContactMessage.objects.count(), 1)
        log.exception.assert_called_once()
        self.assertNotIn("Hello!", str(log.exception.call_args))  # no message content in logs


class PrayerFormTests(TestCase):
    def setUp(self):
        make_site_tree()

    def test_name_and_email_optional(self):
        r = self.client.post("/prayer-box/", {"request": "Please pray for my exams.", "consent": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(PrayerRequest.objects.get().request, "Please pray for my exams.")
        self.assertContains(self.client.get(r.headers["Location"]), "We’ll be praying")

    def test_request_required(self):
        r = self.client.post("/prayer-box/", {"request": " ", "consent": "on"})
        self.assertContains(r, 'id="bf-prayer-request-err" data-default="Fill in this field.">Fill in this field.</p>')
        self.assertEqual(PrayerRequest.objects.count(), 0)
