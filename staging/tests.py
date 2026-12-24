import hashlib
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

from church.tests.utils import make_site_tree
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

    def assertGated(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/review/?next="))

    def assertOpen(self, response):
        self.assertFalse(response.get("Location", "").startswith("/review/"))

    def assertPrivateHeaders(self, response):
        self.assertIn("noindex", response["X-Robots-Tag"])
        self.assertIn("no-store", response["Cache-Control"])

    @override_settings(STAGING=True)
    def test_gate_public_reads(self):
        make_site_tree()
        for url in ("/", "/new-to-bicf/", "/contact/", "/install/"):
            for method in (self.client.get, self.client.head):
                response = method(url)
                self.assertEqual(response.status_code, 200, url)
                self.assertPrivateHeaders(response)
        self.assertNotContains(self.client.get("/install/"), "Sign out of preview")
        self.assertRedirects(self.client.get("/crossroads/"), "/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/crossroads/week"), "/week", fetch_redirect_response=False)
        with self.assertNumQueries(0):  # a constant health check must not keep the database awake
            self.assertEqual(self.client.get("/healthz/").status_code, 200)
        self.assertEqual(self.client.get("/healthz/?db=1").status_code, 200)
        self.assertEqual(self.client.get("/robots.txt").content, b"User-agent: *\nDisallow: /\n")
        for url in ("/sw.js", "/favicon.ico", "/missing-page/", "/uploads/images/missing.jpg",
                    "/signup/no-such-event/", "/signup/no-such-event/calendar.ics",
                    "/signup/no-such-event/availability.json"):
            for method in (self.client.get, self.client.head):
                response = method(url)
                self.assertOpen(response)
                self.assertPrivateHeaders(response)

    @override_settings(STAGING=True)
    def test_gate_private_routes(self):
        make_site_tree()
        for url in ("/admin/", "/admin/pages/", "/staff/", "/documents/1/file.pdf", "/media/file.jpg",
                    "/uploads/documents/file.pdf", "/uploads/original_images/file.jpg",
                    "/admin/signup-sheets/", "/admin/signup-sheets/add/",
                    "/organizer/events/", "/organizer/events/x/", "/organizer/events/x/export.csv"):
            for method in (self.client.get, self.client.head):
                response = method(url)
                self.assertGated(response)
                self.assertPrivateHeaders(response)
        for url in ("/", "/install/", "/uploads/images/a.jpg",
                    "/signup/no-such-event/availability.json", "/healthz/"):
            for method in (self.client.post, self.client.put, self.client.delete, self.client.options):
                self.assertGated(method(url))
        self.assertOpen(self.client.post("/contact/"))  # visitors can write to the church
        for method in (self.client.put, self.client.delete):
            self.assertGated(method("/contact/"))

    @override_settings(STAGING=True)
    def test_gate_sign_in_and_sessions(self):
        response = self.client.get(reverse("review"))
        self.assertContains(response, "Volunteer sign in")
        self.assertContains(response, "browse the website")
        self.assertContains(response, ">Email</label>")
        self.assertContains(response, 'href="/request-access/"')
        self.assertContains(response, "Staff admin › Account requests")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertPrivateHeaders(response)
        request_page = self.client.get("/request-access/")
        self.assertContains(request_page, "an administrator confirms your identity")
        self.assertPrivateHeaders(request_page)
        self.assertEqual(self.client.post("/logout/").status_code, 302)
        user = get_user_model().objects.create_user(username="tester")
        self.client.force_login(user)
        for url in ("/media/missing.jpg", "/uploads/documents/missing.pdf"):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertOpen(self.client.get("/admin/"))  # Wagtail's own permission check applies

    @override_settings(STAGING=False)
    def test_gate_off_outside_staging(self):
        self.assertOpen(self.client.get("/media/missing.jpg"))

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

