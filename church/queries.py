"""Shared read-only queries used by pages, blocks and the context processor.

Models are imported inside functions because blocks.py (imported by models.py)
uses these helpers too.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from django.apps import apps
from django.core.exceptions import AppRegistryNotReady
from django.db import DatabaseError
from django.utils import timezone

PRAGUE = ZoneInfo("Europe/Prague")
DAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def friendly_time(value):
    """'17:00' -> '5 pm', '09:30' -> '9:30 am'. Anything else is returned unchanged."""
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(value or "").strip())
    if not m:
        return value
    hour, minute = int(m.group(1)), m.group(2)
    suffix = "pm" if hour >= 12 else "am"
    h12 = 12 if hour % 12 == 0 else hour % 12
    return f"{h12} {suffix}" if minute == "00" else f"{h12}:{minute} {suffix}"


def prague_today():
    """Today's date in Brno, whatever the server's TIME_ZONE is."""
    return datetime.now(PRAGUE).date()


def upcoming_events(limit=None, parent=None):
    """Live, public CMS event listings from today onwards, soonest first."""
    from .models import EventPage

    qs = EventPage.objects.live().public().filter(date__gte=prague_today())
    if parent is not None:
        qs = qs.child_of(parent)
    qs = qs.order_by("date", "pk").select_related("image")
    pages = list(qs[:limit] if limit else qs)
    sheets = sheets_for(page.signup_slug for page in pages)
    for page in pages:
        page.sheet = sheets.get(page.signup_slug)  # one query for the whole list
    return pages


def sheets_for(slugs):
    """Signup sheets by address, whatever their state."""
    Event, slugs = _event_model(), {slug for slug in slugs if slug}
    if Event is None or not slugs:
        return {}
    return {sheet.slug: sheet for sheet in Event.objects.filter(slug__in=slugs, is_template=False)}


def sorted_groups(include_sunday=True):
    """Weekly groups in week order (Monday first), then by time."""
    from .models import Group

    groups = list(Group.objects.select_related("page", "image"))
    if not include_sunday:
        groups = [g for g in groups if g.day != "Sunday"]
    groups.sort(key=lambda g: (DAY_ORDER.index(g.day) if g.day in DAY_ORDER else 99, g.time, g.sort_order, g.name))
    return groups


def latest_thought():
    from .models import ThoughtPage

    return ThoughtPage.objects.live().public().order_by("-date", "-pk").select_related("image").first()


def _event_model():
    """The events app's Event model (owned by the events app), if installed."""
    try:
        return apps.get_model("events", "Event")
    except (LookupError, ValueError, AppRegistryNotReady):
        return None


def signup_events(upcoming_only=False):
    """Registration-enabled events from the events app. Never includes attendee data."""
    Event = _event_model()
    if Event is None:
        return []
    try:
        qs = Event.objects.filter(is_published=True, is_template=False, status=Event.Status.SCHEDULED)
        if upcoming_only:
            qs = qs.filter(starts_at__gte=timezone.now())
        return list(qs.order_by("starts_at").only("slug", "title", "starts_at", "is_sample"))
    except DatabaseError:
        return []


def signup_choices():
    """Choices for picking a signup in the editor: (slug, "Title (date)")."""
    choices = []
    for event in signup_events():
        when = event.starts_at.astimezone(PRAGUE).strftime("%d %b %Y") if event.starts_at else ""
        choices.append((event.slug, f"{event.title} ({when})" if when else event.title))
    return choices


def signup_url(slug):
    return f"/signup/{slug}/" if slug else ""
