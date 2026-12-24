from django.test import TestCase
from wagtail.models import Site

from church.blocks import FACT_DEFAULTS, MISSION_POINTS, QUARTER_DEFAULTS
from church.models import SiteSettings, VisitPage
from events.tests.helpers import make_event

from .utils import TempMediaMixin, make_site_tree, publish, stream


class PageRenderingTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.tree = make_site_tree()
        home = self.tree["home"]
        home.body = stream(
            ("hero", {"title": "Paths that cross", "highlight": "in Brno.", "intro": "",
                      "primary": {"label": "Plan your first Sunday", "page": None, "url": "/visit/"},
                      "secondary": {"label": "What’s on", "page": self.tree["week"].pk, "url": ""},
                      "quarters": QUARTER_DEFAULTS}),
            ("facts", {"heading": "Your first Sunday, in four parts", "facts": FACT_DEFAULTS,
                       "link": {"label": "Directions and a map", "page": None, "url": "/visit/"}}),
            ("mission", {"label": "Why we’re here", "text": "", "points": MISSION_POINTS,
                         "link": {"label": "What we believe", "page": None, "url": "/what-we-believe/"}}),
            ("weekly_groups", {"heading": "During the week", "include_sunday": False,
                               "link": {"label": "Full schedule", "page": None, "url": "/week/"}}),
            ("upcoming_events", {"heading": "Coming up", "count": 3,
                                 "link": {"label": "All events", "page": None, "url": "/week/"}}),
            ("latest_thought", {"label": "From Going deeper", "link": {"label": "More", "page": None, "url": "/thoughts/"}}),
            ("prayer", {"title": "Where can we pray for you?", "text": "Fill in the prayer box.",
                        "link": {"label": "Open the prayer box", "page": None, "url": "/prayer-box/"}}),
        )
        publish(home)
        make_event(slug="christmas-volunteers")

    def test_home_renders_every_section(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('class="x-hero__title"', html)
        self.assertIn("in&nbsp;Brno.", html)
        self.assertIn('href="/week/"', html)  # secondary button resolved from the chosen page
        self.assertIn("Your first Sunday, in four parts", html)
        self.assertIn(SiteSettings().mission, html)  # empty mission text falls back to settings
        self.assertIn("Young adults Bible study", html)
        self.assertNotIn(">Sunday service<", html)  # home list leaves out Sunday
        self.assertIn("Carols by candlelight", html)
        self.assertIn("Sample event", html)
        self.assertNotIn("Old picnic", html)  # past events drop off
        self.assertIn("/signup/christmas-volunteers/", html)
        self.assertIn("The whole gospel", html)
        self.assertIn("Where can we pray for you?", html)
        self.assertEqual(html.count("<h1"), 1)

    def test_layout_has_menus_and_footer(self):
        html = self.client.get("/").content.decode()
        self.assertIn('aria-label="Main"', html)
        self.assertIn("data-more", html)  # More menu shown because it has a page
        self.assertIn("Contact us", html)
        self.assertIn("New to BICF?", html)  # Join in list
        self.assertIn("we-are@bicf.cz", html)
        self.assertNotIn("demo site", html.lower())
        self.assertNotIn("switch design", html.lower())

    def test_standard_page_with_section_sidebar(self):
        r = self.client.get("/new-to-bicf/")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("We are a group of people.", html)
        self.assertIn("Join us", html)
        self.assertIn("New to BICF? | BICF", html)

    def test_week_page(self):
        r = self.client.get("/week/")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Sunday service", html)
        self.assertIn("Ages 20–35", html)
        self.assertIn("Carols by candlelight", html)
        self.assertNotIn("Old picnic", html)
        self.assertNotIn("places left", html)  # no demo counts

    def test_event_and_thought_pages(self):
        self.assertContains(self.client.get("/week/carols/"), "Sample event")
        self.assertContains(self.client.get("/thoughts/"), "The whole gospel")
        self.assertContains(self.client.get("/thoughts/the-whole-gospel/"), "For God so loved the world.")

    def test_visit_page_uses_settings(self):
        visit = VisitPage(title="Your first Sunday", slug="visit", seo_title="Plan a visit", meet_page=self.tree["contact"],
                          faqs=stream(("faq", {"question": "What should I wear?", "answer": "Anything comfortable."})))
        self.tree["home"].add_child(instance=visit)
        html = self.client.get("/visit/").content.decode()
        self.assertIn("Every Sunday at 5 pm at the Maják Center", html)
        self.assertIn("Get to the Haškova stop", html)
        self.assertIn("Turn left into the courtyard", html)
        self.assertIn("majak-walk.svg", html)
        self.assertIn("OpenStreetMap contributors", html)
        self.assertIn("www.google.com/maps/search/?api=1&amp;query=Dus%C3%ADkova", html)
        self.assertIn("mapy.cz/zakladni", html)
        self.assertNotIn("google.com/maps/dir", html)
        self.assertNotIn("<iframe", html)
        self.assertIn("/contact/?topic=meet#form", html)
        self.assertIn("What should I wear?", html)
        self.assertIn("<title>Plan a visit | BICF</title>", html)

    def test_visit_does_not_show_majak_walk_at_another_address(self):
        self.tree["home"].add_child(instance=VisitPage(title="Visit", slug="visit"))
        settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        settings.address = "New address, Brno"
        settings.map_url = "https://mapy.com/example"
        settings.save()
        response = self.client.get("/visit/")
        self.assertNotContains(response, "majak-walk.svg")
        self.assertContains(response, "query=New%20address%2C%20Brno")
        self.assertContains(response, "https://mapy.com/example")

    def test_settings_changes_show_everywhere(self):
        s = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        s.service_time = "10:30"
        s.save()
        html = self.client.get("/new-to-bicf/").content.decode()
        self.assertIn("10:30 am", html)  # footer

    def test_unpublished_menu_pages_are_left_out(self):
        self.tree["contact"].unpublish()
        html = self.client.get("/").content.decode()
        self.assertNotIn("data-more", html)


class HomeWithoutHeroTests(TestCase):
    def test_home_without_hero_still_has_a_heading(self):
        tree = make_site_tree()
        self.assertEqual(len(tree["home"].body), 0)
        html = self.client.get("/").content.decode()
        self.assertIn('<h1 class="x-sr">', html)
