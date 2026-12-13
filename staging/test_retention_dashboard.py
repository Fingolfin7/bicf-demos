import hashlib
import io
import os
import secrets
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from church.models import ContactMessage, PrayerRequest
from events.notifications import run_scheduler
from events.tests.helpers import TEST_SETTINGS
from .models import PrivacyLog, Scheduler
from .retention import STAGING_HOST, cleanup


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

    def old_prayer(self):
        old = PrayerRequest.objects.create(request="Synthetic request")
        PrayerRequest.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=31))

    def startup(self):
        out = io.StringIO()
        call_command("privacy_cleanup", "--startup", stdout=out)
        return out.getvalue()

    @mock.patch.dict(os.environ, {"RENDER": "true"})
    @override_settings(HOST=STAGING_HOST)
    def test_startup_fallback_runs_on_staging_host_and_logs_empty_checks(self):
        self.old_prayer()
        self.assertIn("prayers: 1", self.startup())
        self.assertFalse(PrayerRequest.objects.exists())
        self.assertEqual(PrivacyLog.objects.get(action="cleanup").counts["prayers"], 1)
        self.startup()  # nothing left, but the check is still recorded
        self.assertEqual(PrivacyLog.objects.filter(action="checked").count(), 1)
        run_scheduler()  # the hourly tick shares the same path
        self.assertEqual(PrivacyLog.objects.filter(action="checked").count(), 2)

    @mock.patch.dict(os.environ, {"RENDER": "true"})
    @override_settings(HOST="bicf-other.onrender.com")
    def test_other_render_host_is_protected(self):
        self.old_prayer()
        self.assertIn("skipped", self.startup())
        stats = run_scheduler()  # other scheduler work still runs
        self.assertIn("sent", stats)
        with self.assertRaises(CommandError):
            call_command("privacy_cleanup", "--apply", stdout=io.StringIO())
        self.assertEqual(PrayerRequest.objects.count(), 1)
        self.assertFalse(PrivacyLog.objects.exists())
        self.assertEqual(cleanup()["prayers"], 1)  # preview still works

    @override_settings(HOST="localhost")
    def test_startup_does_nothing_off_render_but_local_apply_works(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("RENDER", None)
            self.old_prayer()
            self.assertIn("skipped", self.startup())  # HOST is not the staging hostname
            self.assertEqual(PrayerRequest.objects.count(), 1)
            self.assertEqual(cleanup(apply=True)["prayers"], 1)
