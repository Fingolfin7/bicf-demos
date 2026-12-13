import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from church.models import ContactMessage, PrayerRequest
from events.tests.helpers import TEST_SETTINGS
from .models import PrivacyLog, Scheduler


@override_settings(STAGING=True, **TEST_SETTINGS)
class RetentionDashboardTests(TestCase):
    def test_expiry_runs_on_authorized_tick_only(self):
        secret = secrets.token_urlsafe(40)
        Scheduler.objects.create(digest=hashlib.sha256(secret.encode()).hexdigest())
        old = PrayerRequest.objects.create(request="Synthetic request")
        PrayerRequest.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=31))
        self.assertEqual(self.client.post("/tasks/tick/").status_code, 404)
        self.assertEqual(PrayerRequest.objects.count(), 1)
        self.assertEqual(self.client.post("/tasks/tick/", HTTP_AUTHORIZATION="Bearer " + secret).status_code, 204)
        self.assertFalse(PrayerRequest.objects.exists())
        self.assertEqual(PrivacyLog.objects.get(action="cleanup").counts["prayers"], 1)

    def test_dashboard_and_resolving_a_message(self):
        message = ContactMessage.objects.create(topic="Synthetic", email="test@example.test", message="Testing")
        url = "/staff/retention/"
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(User.objects.create_user("helper", is_staff=True))
        self.assertEqual(self.client.post(url, {"resolve": message.pk, "confirmed": "yes"}).status_code, 302)
        self.client.force_login(User.objects.create_superuser("owner"))
        self.assertContains(self.client.get("/staff/"), url)
        self.assertContains(self.client.get(url), "Synthetic")
        self.assertEqual(self.client.post(url, {"resolve": message.pk}).status_code, 400)
        message.refresh_from_db()
        self.assertIsNone(message.resolved_at)
        self.assertRedirects(self.client.post(url, {"resolve": message.pk, "confirmed": "yes"}), url)
        message.refresh_from_db()
        self.assertIsNotNone(message.resolved_at)
        self.assertEqual(PrivacyLog.objects.get(action="resolved").counts, {"contacts": 1})
