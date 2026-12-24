"""Things that used to trip volunteers up: Publish, typed dates and phone photos."""
from datetime import date
from io import BytesIO
from unittest.mock import patch

import pillow_heif
from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from PIL import Image
from wagtail.images import get_image_model
from wagtail.test.utils.form_data import nested_form_data, streamfield

from church import photos
from church.models import EventPage, ThoughtPage

from .utils import make_site_tree


def picture(kind="JPEG", size=(3000, 2000), mode="RGB", name=None, **save):
    data = BytesIO()
    image = Image.new(mode, size, (200, 80, 40, 90)[:len(mode)])
    if kind == "HEIF":
        pillow_heif.from_pillow(image).save(data, quality=60, **save)
    else:
        image.save(data, kind, **save)
    return SimpleUploadedFile(name or f"photo.{'heic' if kind == 'HEIF' else kind.lower()}", data.getvalue())


class EditorTestCase(TestCase):
    def setUp(self):
        self.tree = make_site_tree()
        call_command("setup_church_roles", verbosity=0)
        editor = User.objects.create_user("editor", "editor@example.test")
        editor.groups.add(Group.objects.get(name="Editors"))
        self.client.force_login(editor)


class PhotoTests(EditorTestCase):
    def upload(self, file):
        return self.client.post(reverse("wagtailimages:add_multiple"), {"title": "Choir", "files[]": file},
                                headers={"x-requested-with": "XMLHttpRequest"}).json()

    def test_iphone_photo_becomes_a_small_jpeg(self):
        self.assertTrue(self.upload(picture("HEIF", (4032, 3024)))["success"])
        image = get_image_model().objects.get()
        self.assertEqual((image.width, image.height), (2000, 1500))
        self.assertTrue(image.file.name.endswith(".jpg"))
        self.assertEqual(Image.open(image.file).format, "JPEG")
        self.assertTrue(image.get_rendition("width-1200|format-webp").file.size)

    def test_big_photo_is_turned_the_right_way_up_and_forgets_where_it_was_taken(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # held sideways
        exif.get_ifd(0x8825)[1] = "N"
        small = photos.shrink(picture(exif=exif))
        with Image.open(small) as image:
            self.assertEqual(image.size, (1333, 2000))
            self.assertFalse(image.getexif())

    def test_small_and_see_through_pictures_are_respected(self):
        plain = picture(size=(800, 600))
        self.assertIs(photos.shrink(plain), plain)
        with Image.open(photos.shrink(picture("PNG", mode="RGBA"))) as logo:
            self.assertEqual((logo.format, logo.mode, logo.size), ("PNG", "RGBA", (2000, 1333)))

    def test_damaged_photo_gets_a_clear_message(self):
        whole = picture(quality=95).read()
        answer = self.upload(SimpleUploadedFile("photo.jpg", whole[:len(whole) // 2]))
        self.assertFalse(answer["success"])
        self.assertIn("could not be read", str(answer))
        self.assertFalse(get_image_model().objects.exists())

    def test_far_too_large_photo_is_refused_before_it_is_opened(self):
        big = picture()
        with patch.object(photos, "MOST_PIXELS", 1000), patch("PIL.ImageFile.ImageFile.load") as load:
            self.assertIn("too many megapixels", str(self.upload(big)))
        load.assert_not_called()

    def test_editing_a_title_keeps_the_photo(self):
        self.upload(picture())
        image = get_image_model().objects.get()
        name = image.file.name
        response = self.client.post(reverse("wagtailimages:edit", args=[image.pk]), {
            "title": "New title", "collection": image.collection_id, "tags": "", "description": ""})
        self.assertEqual(response.status_code, 302)
        image.refresh_from_db()
        self.assertEqual((image.title, image.file.name), ("New title", name))


class PageEditorTests(EditorTestCase):
    def test_publish_is_the_main_button_and_nothing_asks_for_approval(self):
        page = EventPage.objects.get(slug="carols")
        for url in (reverse("wagtailadmin_pages:edit", args=[page.pk]),
                    reverse("wagtailadmin_pages:add", args=["church", "thoughtpage", ThoughtPage.objects.first().get_parent().pk])):
            html = self.client.get(url).content.decode()
            footer = html[html.index('class="desk-publish"'):]
            self.assertLess(footer.index("action-publish"), footer.index("action-save"))
            self.assertNotIn("action-submit", html)

    def test_someone_who_may_only_draft_still_gets_the_usual_menu(self):
        group = Group.objects.get(name="Editors")
        group.page_permissions.filter(permission__codename="publish_page").delete()
        html = self.client.get(reverse("wagtailadmin_pages:edit", args=[EventPage.objects.get(slug="carols").pk])).content.decode()
        self.assertIn("action-save", html)
        self.assertNotIn("action-publish", html)

    def test_dates_use_the_browsers_date_box(self):
        parent = ThoughtPage.objects.first().get_parent()
        url = reverse("wagtailadmin_pages:add", args=["church", "thoughtpage", parent.pk])
        self.assertContains(self.client.get(url), '<input type="date" name="date"')
        data = nested_form_data({"title": "Tables", "slug": "tables", "date": "2027-02-10", "author": "Ana", "excerpt": "Hello",
                                 "scripture": "", "body": streamfield([]), "seo_title": "", "search_description": "",
                                 "comments": {"TOTAL_FORMS": 0, "INITIAL_FORMS": 0}, "action-publish": "action-publish"})
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(ThoughtPage.objects.get(slug="tables").date, date(2027, 2, 10))
