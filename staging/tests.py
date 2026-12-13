import hashlib
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Scheduler
from .storage import DatabaseStorage


class StagingTests(TestCase):
    def test_mobile_guide(self):
        response = self.client.get("/install/")
        for label in ("Android", "iPhone", "Chrome", "Safari", "Add to Home Screen", "Open as Web App", "site.webmanifest"):
            self.assertContains(response, label)

    def test_storage(self):
        storage = DatabaseStorage()
        name = storage.save("images/test.jpg", ContentFile(b"test"))
        other = storage.save(name, ContentFile(b"another"))
        self.assertNotEqual(name, other)
        self.assertEqual(DatabaseStorage().open(name).read(), b"test")
        self.assertEqual(storage.size(name), 4)
        self.assertEqual(self.client.get(storage.url(name)).content, b"test")
        self.assertEqual(self.client.get("/uploads/documents/test.jpg").status_code, 404)
        storage.delete(name)
        self.assertFalse(storage.exists(name))

    @override_settings(STAGING=True)
    def test_gate(self):
        for url in ("/", "/install/", "/admin/", "/uploads/images/abc.jpg", "/staff/"):
            response = self.client.get(url)
            self.assertTrue(response.url.startswith("/review/"))
            self.assertIn("noindex", response["X-Robots-Tag"])
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.get("/healthz/").status_code, 200)
        self.assertEqual(self.client.get("/review/")["Referrer-Policy"], "same-origin")
        self.assertContains(self.client.get(reverse("review")), "Private preview")

    @override_settings(STAGING=True)
    @patch("events.notifications.run_scheduler")
    def test_scheduler_auth_and_cooldown(self, run):
        key = "a" * 64
        Scheduler.objects.create(digest=hashlib.sha256(key.encode()).hexdigest())
        self.assertEqual(self.client.post("/tasks/tick/").status_code, 404)
        self.assertEqual(self.client.get("/tasks/tick/").status_code, 405)
        for _ in range(2):
            self.assertEqual(self.client.post("/tasks/tick/", HTTP_AUTHORIZATION="Bearer " + key).status_code, 204)
        run.assert_called_once()

