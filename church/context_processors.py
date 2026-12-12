"""Site-wide data for templates/base.html, computed lazily so admin pages pay nothing."""

from functools import cached_property

from django.conf import settings as django_settings
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from wagtail.models import Page, Site


class Crossroads:
    FALLBACKS = {"visit": "/visit/", "week": "/week/", "thoughts": "/thoughts/",
                 "contact": "/contact/", "prayer": "/prayer-box/", "privacy": "/privacy/"}

    def __init__(self, request):
        self.request = request

    @cached_property
    def site(self):
        site = Site.find_for_request(self.request)
        return site or Site.objects.filter(is_default_site=True).select_related("root_page").first()

    @cached_property
    def settings(self):
        from .models import SiteSettings, settings_for

        return settings_for(SiteSettings, self.request)

    @cached_property
    def _menus(self):
        from .models import MenuSettings, settings_for

        menus = settings_for(MenuSettings, self.request)
        return {
            "join_in": self._items(MenuSettings.pages_in(menus.join_in)),
            "who_we_are": self._items(MenuSettings.pages_in(menus.who_we_are)),
            "more": self._items(MenuSettings.pages_in(menus.more)),
        }

    def _items(self, pages):
        path = self.request.path
        items = []
        for page in pages:
            url = page.get_url(self.request)
            if url:
                items.append({"id": page.pk, "title": page.title, "href": url, "current": url == path})
        return items

    @property
    def join_in(self):
        return self._menus["join_in"]

    @property
    def who_we_are(self):
        return self._menus["who_we_are"]

    @property
    def more(self):
        return self._menus["more"]

    @property
    def more_current(self):
        return any(item["current"] for item in self.more)

    def _find(self, model_name=None, slug=None):
        qs = Page.objects.live()
        if self.site is not None:
            qs = qs.descendant_of(self.site.root_page, inclusive=True)
        if model_name:
            qs = qs.filter(content_type__app_label="church", content_type__model=model_name)
        if slug:
            qs = qs.filter(slug=slug)
        page = qs.order_by("path").first()
        return page.get_url(self.request) if page else None

    @cached_property
    def links(self):
        found = {
            "home": self.site.root_page.get_url(self.request) if self.site else None,
            "visit": self._find("visitpage"),
            "week": self._find("weekpage"),
            "thoughts": self._find("thoughtindexpage"),
            "contact": self._find(slug="contact"),
            "prayer": self._find(slug="prayer-box"),
            "privacy": self._find(slug="privacy"),
        }
        return {key: url or self.FALLBACKS.get(key, "/") for key, url in found.items()}

    @cached_property
    def nav(self):
        path = self.request.path
        items = [("visit", "Visit"), ("week", "This week"), ("thoughts", "Going deeper"), ("contact", "Contact")]
        return [{"href": self.links[k], "label": label, "current": self.links[k] == path} for k, label in items]

    @cached_property
    def more_extra(self):
        """On phones the top bar folds into the menu: add More pages it doesn't already list."""
        listed = {item["id"] for item in self.join_in + self.who_we_are}
        nav_hrefs = {item["href"] for item in self.nav}
        return [item for item in self.more if item["id"] not in listed and item["href"] not in nav_hrefs]

    @property
    def year(self):
        return timezone.now().year

    @property
    def noindex(self):
        return getattr(django_settings, "CHURCH_NOINDEX", True)


def crossroads(request):
    return {"crossroads": SimpleLazyObject(lambda: Crossroads(request))}
