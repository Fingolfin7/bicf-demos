from datetime import datetime, timezone

from django.test import SimpleTestCase

from church.blocks import LinkValue, LinkBlock
from church.templatetags.crossroads_tags import first_time, friendly_time, nbsp, prague


class FilterTests(SimpleTestCase):
    def test_friendly_time(self):
        self.assertEqual(friendly_time("17:00"), "5 pm")
        self.assertEqual(friendly_time("09:30"), "9:30 am")
        self.assertEqual(friendly_time("00:00"), "12 am")
        self.assertEqual(friendly_time("12:15"), "12:15 pm")
        self.assertEqual(friendly_time("after the service"), "after the service")

    def test_first_time(self):
        self.assertEqual(first_time("Friday 18:00 to Sunday 14:00"), "18:00")
        self.assertEqual(first_time("after the service"), "")
        self.assertEqual(first_time(None), "")

    def test_nbsp_escapes(self):
        self.assertEqual(nbsp("in Brno."), "in&nbsp;Brno.")
        self.assertEqual(nbsp("<b> x"), "&lt;b&gt;&nbsp;x")

    def test_prague_converts_to_local_time(self):
        utc = datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(prague(utc).hour, 17)


class LinkValueTests(SimpleTestCase):
    def link(self, url):
        return LinkBlock().to_python({"label": "x", "page": None, "url": url})

    def test_url_fallback(self):
        self.assertIsInstance(self.link("/week/"), LinkValue)
        self.assertEqual(self.link("/week/").href, "/week/")
        self.assertEqual(self.link("mailto:we-are@bicf.cz").href, "mailto:we-are@bicf.cz")

    def test_unsafe_urls_are_dropped(self):
        self.assertEqual(self.link("javascript:alert(1)").href, "")
        self.assertEqual(self.link("//evil.example").href, "")
