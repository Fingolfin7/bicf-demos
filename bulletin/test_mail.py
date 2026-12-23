from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from events import inbox
from events.tests.helpers import make_event
from . import mail
from .models import Announcement, EmailPreference

ADDRESS = "owner@example.org"
PATH = "/app/details/"


@override_settings(STAGING=True, HOST=inbox.TEST_HOST, SITE_URL="https://" + inbox.TEST_HOST,
                   BICF_TEST_RECIPIENT=ADDRESS, BREVO_SENDER_EMAIL=ADDRESS, BREVO_API_KEY="mock",
                   EVENTS_EMAIL_BACKEND=None)
class EmailTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser("owner", email=ADDRESS)
        http = patch("events.notifications.requests.post")
        self.post = http.start()
        self.addCleanup(http.stop)
        self.post.return_value.status_code = 201
        self.post.return_value.json.return_value = {"messageId": "mock-ack"}

    def publish(self, event=None):
        return mail.deliver(Announcement.objects.create(title="News", message="Testing", event=event))

    def test_guest_simulation_only(self):
        self.assertContains(self.client.get(PATH), "Signup autofill")
        self.assertEqual(self.client.post(PATH, {"scope": "owner", "news": "on"}).status_code, 400)
        form = {"scope": "preview", "news": "on", "email": ADDRESS}
        self.assertEqual(Client(enforce_csrf_checks=True).post(PATH, form).status_code, 403)
        self.client.post(PATH, form)
        self.assertTrue(self.client.get(PATH).context["preference"].news)
        self.assertIsNone(Client().get(PATH).context["preference"])
        self.assertEqual(self.publish(make_event()[0]), "No subscribers")
        self.assertEqual(self.publish(), "1 simulated")
        data = self.post.call_args.kwargs["json"]
        self.assertEqual(data["headers"]["X-Sib-Sandbox"], "drop")
        self.assertEqual(data["to"], [{"email": "preview@example.test"}])
        self.assertNotIn("/unsubscribe/", data["textContent"])
        EmailPreference.objects.update(updated=timezone.now() - timedelta(days=15))
        self.assertEqual(self.publish(), "No subscribers")

    def test_owner_opt_in_and_unsubscribe(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.publish(), "No subscribers")
        self.client.post(PATH, {"scope": "owner", "events": "on", "email": "other@example.org"})
        preference = EmailPreference.objects.get()
        self.assertEqual(self.publish(), "No subscribers")
        self.assertEqual(self.publish(make_event()[0]), "Owner accepted")
        data = self.post.call_args.kwargs["json"]
        self.assertEqual(data["to"], [{"email": ADDRESS}])
        self.assertNotIn("X-Sib-Sandbox", data["headers"])
        stop = f"/app/unsubscribe/{preference.token}/"
        self.assertIn(stop, data["textContent"])
        self.assertEqual(Client().get(stop).status_code, 200)
        self.assertTrue(EmailPreference.objects.exists())
        self.assertEqual(Client().post(stop).status_code, 200)
        self.assertFalse(EmailPreference.objects.exists())
        self.post.assert_called_once()

    def test_admin_email_separate_from_phone_and_rechecks_eligibility(self):
        self.client.force_login(self.owner)
        self.client.post(PATH, {"scope": "owner", "news": "on"})
        with patch.object(mail.executor, "submit") as submit, self.captureOnCommitCallbacks(execute=True):
            self.client.post("/staff/bulletin/announcement/add/",
                             {"title": "News", "message": "Test", "email": "on", "confirm": "on"})
        notice = Announcement.objects.get()
        submit.assert_called_once_with(mail.broadcast, notice.pk)
        self.assertEqual(notice.delivery, "In app only")
        self.owner.is_active = False
        self.owner.save()
        self.assertEqual(mail.deliver(notice), "Owner unavailable")
        self.post.assert_not_called()
