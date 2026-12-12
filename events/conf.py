"""Settings with safe defaults for the events app."""

from zoneinfo import ZoneInfo

from django.conf import settings


def get(name, default=None):
    return getattr(settings, name, default)


def local_tz():
    return ZoneInfo(get("EVENTS_TIME_ZONE", "Europe/Prague"))


def site_url():
    return (get("SITE_URL", "") or "http://localhost:8000").rstrip("/")


def offer_hours():
    return int(get("EVENTS_WAITLIST_OFFER_HOURS", 24))


def reminder_hours():
    return int(get("EVENTS_REMINDER_HOURS", 48))


def max_attempts():
    return int(get("EVENTS_EMAIL_MAX_ATTEMPTS", 6))


def send_on_commit():
    return bool(get("EVENTS_SEND_ON_COMMIT", True))
