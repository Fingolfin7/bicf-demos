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


# Reserved names that can never receive mail, so a test signup is only ever simulated.
RESERVED_MAIL = (".test", ".invalid", ".example", ".localhost", "@example.com", "@example.org", "@example.net")


def live_email():
    """Real signup email needs the switch and a configured sender."""
    return bool(get("EVENTS_LIVE_EMAIL", False) and get("BREVO_API_KEY") and get("BREVO_SENDER_EMAIL"))


def delivers_to(address):
    return live_email() and not (address or "").strip().lower().endswith(RESERVED_MAIL)


def daily_email_limit():
    return int(get("EVENTS_EMAIL_DAILY_LIMIT", 150))


def daily_recipient_limit():
    """Stops the public form being used to flood somebody else's inbox."""
    return int(get("EVENTS_EMAIL_RECIPIENT_LIMIT", 12))


def max_attempts():
    return int(get("EVENTS_EMAIL_MAX_ATTEMPTS", 6))


def send_on_commit():
    return bool(get("EVENTS_SEND_ON_COMMIT", True))
