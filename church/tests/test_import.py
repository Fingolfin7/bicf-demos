import json
import shutil
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase
from PIL import Image as PILImage
from wagtail.images import get_image_model
from wagtail.models import Page, Site

from church.models import (EventPage, Group, HomePage, ImportRecord, MenuSettings, SiteSettings, StandardPage,
                           ThoughtPage, VisitPage, WeekPage)

from .utils import TempMediaMixin

SETTINGS = {
    "name": "Brno International Christian Fellowship", "shortName": "BICF", "tagline": "Paths that cross in Brno",
    "intro": "We are an English-speaking church in Brno.", "mission": "To honor God.",
    "serviceDay": "Sunday", "serviceTime": "17:00", "venue": "Maják Center", "address": "Dusíkova 5, 638 00 Brno",
    "area": "Brno-Lesná", "mapUrl": "https://mapy.cz/zakladni?q=Dusikova", "email": "we-are@bicf.cz",
    "facebook": "https://www.facebook.com/BrnoInternationalChristianFellowship",
    "directions": [{"step": "Get to the Haškova stop", "detail": "Use IDOS."}],
}


class ImportTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="church-import-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        c = self.dir / "content"
        for sub in ("pages", "events", "groups", "thoughts"):
            (c / sub).mkdir(parents=True)
        (c / "settings.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
        (c / "menus.json").write_text(json.dumps({"more": ["contact", "test-page"], "joinIn": ["new-to-bicf"],
                                                  "whoWeAre": ["missing-page"]}), encoding="utf-8")
        self.write("pages/new-to-bicf.md", 'title: "New to BICF?"\nsummary: "Welcome!"\nimage: "/media/bicf/worship-joy.webp"',
                   "Thanks for taking a moment.\n\n## Not sure about God?\n\nThat's ok.")
        self.write("pages/contact.md", 'title: "Contact us"\nsummary: "Send us a message."\nform: "contact"',
                   "Email [us](mailto:we-are@bicf.cz).")
        self.write("pages/prayer-box.md", 'title: "Prayer box"\nsummary: "We pray."\nform: "prayer-request"', "Fill this in.")
        self.write("pages/test-page.md", "title: Test Page\nsummary: Testing", "# Poem")
        self.write("events/carols.md", 'title: Carols\ndate: 2099-12-20\ntime: "17:00"\nlocation: Maják Center\n'
                   "summary: Carols.\nimage: /media/bicf/worship-joy.webp\nsignup: christmas-volunteers", "Candles.")
        self.write("thoughts/the-whole-gospel.md", 'title: "The Whole Gospel…"\ndate: 2011-03-15\nauthor: BICF\n'
                   'excerpt: "An excerpt."\nscripture: "For God so loved the world."', "Body text.")
        (c / "groups" / "young-adults.yml").write_text(
            'name: "Young adults"\nday: "Thursday"\ntime: "19:00"\nplace: "Central Brno"\naudience: "Ages 20–35"\n'
            'description: "Fun."\nimage: "/media/bicf/worship-joy.webp"\npage: "new-to-bicf"\norder: 6\n', encoding="utf-8")
        media = self.dir / "media"
        media.mkdir()
        PILImage.new("RGB", (1400, 900), (10, 119, 192)).save(media / "worship-joy.webp", "WEBP")
        PILImage.new("RGB", (720, 460), (10, 119, 192)).save(media / "worship-joy-sm.webp", "WEBP")
        self.content, self.media = c, media

    def write(self, rel, front, body):
        (self.dir / "content" / rel).write_text(f"---\n{front}\n---\n\n{body}\n", encoding="utf-8")

    def run_import(self, *extra):
        out = StringIO()
        call_command("import_content", "--content", str(self.content), "--media", str(self.media), *extra, stdout=out)
        return out.getvalue()

    def test_first_import_builds_the_site(self):
        self.run_import()
        site = Site.objects.get(is_default_site=True)
        home = site.root_page.specific
        self.assertIsInstance(home, HomePage)
        self.assertEqual([b.block_type for b in home.body][:2], ["hero", "facts"])
        self.assertFalse(Page.objects.filter(title__startswith="Welcome to your new Wagtail site").exists())

        about = StandardPage.objects.get(slug="new-to-bicf")
        self.assertEqual(about.summary, "Welcome!")
        self.assertIsNotNone(about.image)
        self.assertIn("<h2>Not sure about God?</h2>", about.body[0].value.source)
        self.assertEqual(StandardPage.objects.get(slug="contact").form, "contact")
        self.assertEqual(StandardPage.objects.get(slug="prayer-box").form, "prayer")
        self.assertFalse(StandardPage.objects.filter(slug="test-page").exists())

        self.assertEqual(get_image_model().objects.count(), 1)  # -sm copies skipped
        event = EventPage.objects.get(slug="carols")
        self.assertTrue(event.is_sample)
        self.assertEqual(event.signup_slug, "christmas-volunteers")
        self.assertIsInstance(event.get_parent().specific, WeekPage)
        self.assertEqual(ThoughtPage.objects.get().scripture, "For God so loved the world.")
        self.assertTrue(VisitPage.objects.exists())

        group = Group.objects.get(slug="young-adults")
        self.assertEqual((group.page, group.sort_order), (about.page_ptr, 6))

        s = SiteSettings.for_site(site)
        self.assertEqual(s.intro, "We are an English-speaking church in Brno.")
        self.assertEqual(s.directions[0].value["step"], "Get to the Haškova stop")
        menus = MenuSettings.for_site(site)
        self.assertEqual([p.slug for p in MenuSettings.pages_in(menus.more)], ["contact"])
        self.assertEqual([p.slug for p in MenuSettings.pages_in(menus.join_in)], ["new-to-bicf"])

        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Carols")
        self.assertContains(r, "srcset=")
        self.assertEqual(self.client.get("/contact/").status_code, 200)
        self.assertEqual(self.client.get("/week/carols/").status_code, 200)

    def test_repeat_import_changes_nothing(self):
        self.run_import()
        records = {r.key: (r.source_hash, r.revision_id, r.state_hash) for r in ImportRecord.objects.all()}
        pages = Page.objects.count()
        out = self.run_import()
        self.assertEqual(Page.objects.count(), pages)
        self.assertEqual({r.key: (r.source_hash, r.revision_id, r.state_hash) for r in ImportRecord.objects.all()}, records)
        self.assertNotIn("updated", out)
        self.assertNotIn("created", out)

    def test_volunteer_edits_survive_reimport(self):
        self.run_import()
        about = StandardPage.objects.get(slug="new-to-bicf")
        about.summary = "Edited by a volunteer"
        about.save_revision().publish()
        settings_obj = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        settings_obj.intro = "Volunteer intro"
        settings_obj.save()

        self.write("pages/new-to-bicf.md", 'title: "New to BICF?"\nsummary: "Changed upstream"', "New text.")
        data = dict(SETTINGS, intro="Upstream intro")
        (self.content / "settings.json").write_text(json.dumps(data), encoding="utf-8")
        out = self.run_import()

        self.assertEqual(StandardPage.objects.get(slug="new-to-bicf").summary, "Edited by a volunteer")
        self.assertEqual(SiteSettings.for_site(Site.objects.get(is_default_site=True)).intro, "Volunteer intro")
        self.assertIn("edited in the CMS", out)

    def test_unedited_pages_follow_source_changes(self):
        self.run_import()
        self.write("pages/contact.md", 'title: "Contact us"\nsummary: "New summary"\nform: "contact"', "Hi.")
        self.run_import()
        self.assertEqual(StandardPage.objects.get(slug="contact").summary, "New summary")

    def test_drafts_count_as_edits(self):
        self.run_import()
        page = StandardPage.objects.get(slug="contact")
        page.summary = "Draft only"
        page.save_revision()  # not published
        self.write("pages/contact.md", 'title: "Contact us"\nsummary: "Upstream"\nform: "contact"', "Hi.")
        self.run_import()
        page.refresh_from_db()
        self.assertEqual(page.summary, "Send us a message.")
        self.assertEqual(page.get_latest_revision_as_object().summary, "Draft only")

    def test_deleted_pages_are_not_recreated(self):
        self.run_import()
        StandardPage.objects.get(slug="prayer-box").delete()
        self.run_import()
        self.assertFalse(StandardPage.objects.filter(slug="prayer-box").exists())

    def test_force_overwrites_edits(self):
        self.run_import()
        page = StandardPage.objects.get(slug="contact")
        page.summary = "Edited"
        page.save_revision().publish()
        self.run_import("--force")
        self.assertEqual(StandardPage.objects.get(slug="contact").summary, "Send us a message.")


@unittest.skipUnless((Path(settings.BASE_DIR) / "src" / "content" / "settings.json").exists(), "repository content not present")
class RealContentImportTests(TempMediaMixin, TestCase):
    def test_repository_content_imports_and_renders(self):
        call_command("import_content", "--no-media", stdout=StringIO())
        self.assertGreaterEqual(StandardPage.objects.count(), 10)
        self.assertFalse(StandardPage.objects.filter(slug="test-page").exists())
        self.assertEqual(EventPage.objects.filter(is_sample=False).count(), 0)
        self.assertGreaterEqual(Group.objects.count(), 9)
        self.assertGreaterEqual(ThoughtPage.objects.count(), 8)
        for path in ("/", "/visit/", "/week/", "/thoughts/", "/new-to-bicf/", "/contact/", "/prayer-box/",
                     "/thoughts/the-body-is-a-unit/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
