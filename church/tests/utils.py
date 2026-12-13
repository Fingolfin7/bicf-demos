import json
import shutil
import tempfile
import uuid
from datetime import timedelta

from django.test import override_settings
from wagtail.models import Page, Site

from church.models import EventPage, Group, HomePage, MenuSettings, StandardPage, ThoughtIndexPage, ThoughtPage, WeekPage
from church.queries import prague_today


def stream(*items):
    return json.dumps([{"type": t, "value": v, "id": str(uuid.uuid4())} for t, v in items])


class TempMediaMixin:
    """Keep uploaded files and renditions out of the real uploads folder."""

    @classmethod
    def setUpClass(cls):
        cls._media_dir = tempfile.mkdtemp(prefix="church-tests-")
        cls._media_override = override_settings(MEDIA_ROOT=cls._media_dir)
        cls._media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media_override.disable()
        shutil.rmtree(cls._media_dir, ignore_errors=True)


def make_home(body="[]"):
    root = Page.get_first_root_node()
    home = HomePage(title="Home", slug=f"home-{uuid.uuid4().hex[:6]}", body=body)
    root.add_child(instance=home)
    site = Site.objects.filter(is_default_site=True).first()
    if site is None:
        Site.objects.create(hostname="localhost", port=80, root_page=home, is_default_site=True)
    else:
        site.root_page = home
        site.save()
    return home


def publish(page):
    page.save_revision().publish()
    return page


def make_site_tree():
    """A small site: home, two pages in menus, week with events, thoughts, groups."""
    home = make_home()
    about = StandardPage(title="New to BICF?", slug="new-to-bicf", summary="Welcome!",
                         body=stream(("paragraph", "<p>We are a group of people.</p>")))
    home.add_child(instance=about)
    contact = StandardPage(title="Contact us", slug="contact", summary="Send us a message.", form="contact")
    home.add_child(instance=contact)
    prayer = StandardPage(title="Prayer box", slug="prayer-box", summary="We will pray.", form="prayer")
    home.add_child(instance=prayer)
    week = WeekPage(title="This week", slug="week")
    home.add_child(instance=week)
    today = prague_today()
    week.add_child(instance=EventPage(title="Carols by candlelight", slug="carols", date=today + timedelta(days=5),
                                      time="17:00", location="Maják Center", summary="Carols in many languages.",
                                      signup_slug="christmas-volunteers", is_sample=True))
    week.add_child(instance=EventPage(title="Old picnic", slug="old-picnic", date=today - timedelta(days=3),
                                      time="12:00", location="Park", summary="Already happened."))
    thoughts = ThoughtIndexPage(title="Going deeper", slug="thoughts")
    home.add_child(instance=thoughts)
    thoughts.add_child(instance=ThoughtPage(title="The whole gospel", slug="the-whole-gospel", date=today - timedelta(days=900),
                                            author="BICF", excerpt="An excerpt.", scripture="For God so loved the world."))
    Group.objects.create(slug="young-adults", name="Young adults Bible study", day="Thursday", time="19:00",
                         place="Central Brno", audience="Ages 20–35", description="Fun.", page=about)
    Group.objects.create(slug="sunday", name="Sunday service", day="Sunday", time="17:00",
                         place="Maják Center", audience="Everyone", description="Worship.")
    menus = MenuSettings.for_site(Site.objects.get(is_default_site=True))
    menus.join_in = stream(("page", about.pk))
    menus.who_we_are = stream()
    menus.more = stream(("page", contact.pk))
    menus.save()
    return {"home": home, "about": about, "contact": contact, "prayer": prayer, "week": week, "thoughts": thoughts}
