"""The site must not wake the free database, or send photos again, without a reason."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.core.files.base import ContentFile
from django.core.files.images import ImageFile
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from wagtail.images import get_image_model
from wagtail.models import PageViewRestriction

from bicf.settings import static_headers
from bulletin import ticker
from bulletin.models import Announcement, ScheduledAlert
from church.models import ThoughtPage
from church.templatetags.crossroads_tags import picture
from church.tests.utils import make_site_tree
from events import services
from events.models import Notification, Registration
from events.tests.helpers import make_event
from .models import Upload
from .storage import DatabaseStorage

BYTES = '"staging_upload"."data"'


@override_settings(STAGING=True)
class PhotoTests(TestCase):
    def setUp(self):
        cache.clear()  # Wagtail remembers photo sizes by number, and SQLite reuses numbers between tests
        caches["photos"].clear()
        self.addCleanup(caches["photos"].clear)
        self.page = make_site_tree()["about"]
        source = settings.BASE_DIR / "public/media/bicf/ya-market.webp"
        with source.open("rb") as fp:
            self.photo = get_image_model().objects.create(title="Market", file=ImageFile(fp, name=source.name))
        self.page.image = self.photo
        with self.captureOnCommitCallbacks(execute=True):
            self.page.save_revision().publish()
        self.url = self.photo.get_rendition("width-720|format-webp").url

    def reads(self, **headers):
        """The response, and how often the file itself was read from the database."""
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url, headers=headers or None)
        return response, sum(BYTES in q["sql"] for q in queries)

    def test_a_photo_is_read_once_and_kept_by_the_browser(self):
        first, count = self.reads()
        self.assertEqual((first.status_code, count), (200, 1))
        self.assertEqual(first["Cache-Control"], "private, max-age=86400")  # never by a shared cache
        self.assertNotIn("Cookie", first.get("Vary", ""))
        again, count = self.reads()
        self.assertEqual((again.content, count), (first.content, 0))
        unchanged, count = self.reads(**{"if-none-match": first["ETag"]})
        self.assertEqual((unchanged.status_code, unchanged.content, count), (304, b"", 0))
        self.assertEqual(unchanged["Cache-Control"], "private, max-age=86400")

    def test_an_unpublished_photo_stops_at_once(self):
        first, _ = self.reads()
        self.page.refresh_from_db()
        self.page.unpublish()
        for headers in ({}, {"if-none-match": first["ETag"]}):
            gone, _ = self.reads(**headers)
            self.assertEqual(gone.status_code, 404)
            self.assertIn("no-store", gone["Cache-Control"])

    def test_a_reused_name_shows_the_new_photo(self):
        first, _ = self.reads()
        name = self.url.removeprefix("/uploads/")
        storage = DatabaseStorage()
        storage.delete(name)
        self.assertEqual(self.reads()[0].status_code, 404)
        self.assertEqual(storage.save(name, ContentFile(b"new photo")), name)
        Upload.objects.filter(pk=name).update(created=timezone.now() + timedelta(seconds=1))
        new, _ = self.reads(**{"if-none-match": first["ETag"]})
        self.assertEqual((new.status_code, new.content), (200, b"new photo"))

    def test_photos_of_private_pages_are_not_kept(self):
        PageViewRestriction.objects.create(page=self.page, restriction_type="login")
        self.assertEqual(self.reads()[0].status_code, 404)
        self.client.force_login(get_user_model().objects.create_user("volunteer"))
        response, _ = self.reads()
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])

    def test_three_sizes_are_offered_and_public(self):
        html = picture(self.photo, sizes="136px")
        for width in (480, 720, 1200):
            url = self.photo.get_rendition(f"width-{width}|format-webp").url
            self.assertIn(f"{url} {width}w", html)
            self.assertEqual(self.client.get(url).status_code, 200)


@override_settings(STAGING=True)
class QuietDatabaseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def ask(self, queries=None):
        if queries is None:
            return self.client.get("/app/latest/").json()["id"]
        with self.assertNumQueries(queries):
            return self.ask()

    def test_open_app_pages_do_not_wake_the_database(self):
        session = self.client.session  # a visitor who has signed up for something has one
        session["own_bookings"] = ["x"]
        session.save()
        self.assertEqual(self.ask(), 0)
        self.assertEqual(self.ask(0), 0)
        notice = Announcement.objects.create(title="Room change", message="Upstairs")
        self.assertEqual(self.ask(), notice.pk)
        self.assertEqual(self.ask(0), notice.pk)
        notice.delete()
        self.assertEqual(self.ask(), 0)

    def test_a_notice_about_a_withdrawn_article_disappears(self):
        make_site_tree()
        article = ThoughtPage.objects.live().first()
        notice = Announcement.objects.create(title="New article", message="Read", reading=article)
        self.assertEqual(self.ask(), notice.pk)
        restriction = PageViewRestriction.objects.create(page=article, restriction_type="login")
        self.assertEqual(self.ask(), 0)
        restriction.delete()
        self.assertEqual(self.ask(), notice.pk)
        article.unpublish()
        self.assertEqual(self.ask(), 0)

    def test_an_answer_from_before_the_commit_is_not_kept(self):
        with self.captureOnCommitCallbacks(execute=True):
            notice = Announcement.objects.create(title="Room change", message="Upstairs")
            cache.set(f"latest:{cache.get('latest:version')}", 0)  # another visitor asked too early
        self.assertEqual(self.ask(), notice.pk)

    def test_scanners_are_turned_away_without_the_database(self):
        for path in ("/wp-login.php", "/.env", "/.git/config", "/wp-admin/", "/old/index.PHP", "/wp-json/wp/v2/users"):
            with self.assertNumQueries(0):
                response = self.client.get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertIn("no-store", response["Cache-Control"])
        make_site_tree()
        for path in ("/", "/new-to-bicf/", "/robots.txt"):
            self.assertEqual(self.client.get(path).status_code, 200)


class TickerTests(TestCase):
    def test_it_rests_for_an_hour_when_nothing_is_due(self):
        self.assertEqual(ticker.check(), 3600)
        ScheduledAlert.objects.create(title="Paused", paused=True, next_at=timezone.now() + timedelta(minutes=5))
        self.assertEqual(ticker.check(), 3600)

    def test_it_wakes_for_a_retry_a_stuck_email_and_a_waitlist_deadline(self):
        event, slot = make_event(capacity=1)
        reg = Registration.objects.create(event=event, slot=slot, name="A", email="a@example.test", consent=True,
                                          submission_key=uuid4())
        soon = timezone.now() + timedelta(minutes=10)
        email = Notification.objects.create(event=event, registration=reg, kind="confirmation", dedup_key="x",
                                            to_email=reg.email, next_attempt_at=soon)
        self.assertTrue(500 < ticker.check() <= 600)
        Notification.objects.filter(pk=email.pk).update(status="sending", locked_until=soon)
        self.assertTrue(500 < ticker.check() <= 600)
        email.delete()
        self.assertEqual(ticker.check(), 3600)
        Registration.objects.filter(pk=reg.pk).update(status="offered", offer_expires_at=soon)
        self.assertTrue(500 < ticker.check() <= 600)

    def test_a_failed_email_and_a_moved_event_wake_it(self):
        event, _ = make_event()
        for result, expected in (("sent", 0), ("retry", 1)):
            with patch("events.notifications.process_outbox", return_value={"retry": 0, "sent": 0, result: 1}), \
                    patch("bulletin.ticker.nudge") as nudge:
                services._send_soon(1)
            self.assertEqual(nudge.call_count, expected)
        with patch("bulletin.ticker.nudge") as nudge, self.captureOnCommitCallbacks(execute=True):
            event.save()
        nudge.assert_called()


class FontTests(SimpleTestCase):
    def test_only_font_files_are_kept_long(self):
        for url, kept in (("/static/fonts/files/a.woff2", True), ("/static/fonts/archivo.css", False),
                          ("/static/js/site.js", False)):
            headers = {"Cache-Control": "max-age=60, public"}
            static_headers(headers, "", url)
            self.assertEqual("2592000" in headers["Cache-Control"], kept)
