from django.conf import settings
from django.test import Client
from django.core.files.images import ImageFile
from django.test import TestCase, override_settings
from django.urls import reverse
from wagtail.images import get_image_model
from wagtail.models import PageViewRestriction

from church.tests.utils import make_site_tree
from events import privacy
from events.models import Registration
from events.tests.helpers import make_event


@override_settings(STAGING=True)
class VisitorTests(TestCase):
    def test_only_live_public_web_photos(self):
        page = make_site_tree()["about"]
        source = settings.BASE_DIR / "public/media/bicf/ya-market.webp"
        with source.open("rb") as fp:
            photo = get_image_model().objects.create(title="Market", file=ImageFile(fp, name=source.name))
        url = photo.get_rendition("width-720|format-webp").url
        page.image = photo
        draft = page.save_revision()
        self.assertEqual(self.client.get(url).status_code, 404)
        preview = reverse("wagtailadmin_pages:view_draft", args=[page.pk])
        self.assertTrue(self.client.get(preview)["Location"].startswith("/review/"))
        with self.captureOnCommitCallbacks(execute=True):
            draft.publish()
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(photo.file.url).status_code, 302)
        self.assertEqual(self.client.get(photo.get_rendition("width-150").url).status_code, 404)
        restriction = PageViewRestriction.objects.create(page=page, restriction_type="login")
        self.assertEqual(self.client.get(url).status_code, 404)
        restriction.delete()
        page.refresh_from_db()
        page.unpublish()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get("/new-to-bicf/").status_code, 404)

    def test_anonymous_signup_requires_csrf_and_signed_actions(self):
        make_site_tree()
        event, slot = make_event()
        url = reverse("events:signup", args=[event.slug])
        response = self.client.get(url)
        self.assertContains(response, slot.label)
        self.assertContains(response, 'name="email"')
        token = response.context["notice_token"]
        self.assertEqual(Client(enforce_csrf_checks=True).post(url).status_code, 403)
        self.assertEqual(Client(enforce_csrf_checks=True).post(url, {privacy.TOKEN_FIELD: token}).status_code, 403)
        unsigned = self.client.post(url)  # no notice token: rejected as a stale form
        self.assertEqual(unsigned.status_code, 400)
        self.assertContains(unsigned, privacy.STALE_MESSAGE, status_code=400)
        signed = self.client.post(url, {privacy.TOKEN_FIELD: token})  # signed but empty: field validation runs
        self.assertEqual(signed.status_code, 400)
        self.assertNotContains(signed, privacy.STALE_MESSAGE, status_code=400)
        self.assertIn("consent", signed.context["form"].errors)
        self.assertFalse(Registration.objects.exists())
        for path in (url + 'thanks/', '/signup/cancel/bad/', '/signup/offer/bad/'):
            self.assertEqual(self.client.get(path).status_code, 404)
