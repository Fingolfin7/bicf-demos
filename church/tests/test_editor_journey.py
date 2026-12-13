from io import StringIO
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.files.images import ImageFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from wagtail.images import get_image_model

from .utils import make_site_tree, stream


class EditorJourneyTests(TestCase):
    def test_ministry_draft_preview_publish_restore(self):
        page = make_site_tree()["about"]
        original = page.save_revision()
        original.publish()
        call_command("seed_events", stdout=StringIO())
        call_command("setup_church_roles", stdout=StringIO())
        editor = User.objects.create_user(username="volunteer")
        editor.groups.add(Group.objects.get(name="Editors"))
        self.assertTrue(page.permissions_for_user(editor).can_publish())
        self.assertFalse(editor.has_perm("events.view_attendees"))
        self.client.force_login(editor)
        self.assertEqual(self.client.get(reverse("wagtailadmin_pages:edit", args=[page.pk])).status_code, 200)
        source = Path(settings.BASE_DIR) / "public/media/bicf/ya-market.webp"
        with source.open("rb") as fp:
            image = get_image_model().objects.create(title="Market", file=ImageFile(fp, name=source.name))
        page.body = stream(
            ("events", {"heading": "Upcoming activities", "count": 2}),
            ("image", {"image": image.pk, "alt": "Test photograph", "caption": "Christmas market"}),
            ("paragraph", "<p>Ministry draft</p>"),
            ("signup", {"signup": "church-weekend", "label": "Join the weekend"}),
        )
        draft = page.save_revision(user=editor)
        self.assertNotContains(self.client.get(page.url), "Ministry draft")
        preview = self.client.get(reverse("wagtailadmin_pages:view_draft", args=[page.pk]))
        for fragment in ("Upcoming activities", "Test photograph", "Ministry draft", "/signup/church-weekend/"):
            self.assertContains(preview, fragment)
        draft.publish(user=editor)
        live = self.client.get(page.url).content.decode()
        self.assertLess(live.index("Upcoming activities"), live.index("Ministry draft"))
        original.as_object().save_revision(user=editor).publish(user=editor)
        self.assertNotContains(self.client.get(page.url), "Ministry draft")

