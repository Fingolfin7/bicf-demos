import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from events import services
from events.models import Event, Slot
from events.notifications import PermanentSendError, SinkBackend, TransientSendError

PRAGUE = ZoneInfo("Europe/Prague")

TEST_SETTINGS = dict(
    BREVO_API_KEY="",
    BREVO_SENDER_EMAIL="",
    EVENTS_EMAIL_BACKEND=None,
    EVENTS_SEND_ON_COMMIT=False,
    SITE_URL="https://staging.example.test",
)


def make_event(slug="potluck", capacity=1, waitlist=True, days=10, **kwargs):
    defaults = dict(
        title="Potluck",
        starts_at=timezone.now() + timedelta(days=days),
        location="Maják Center",
        summary="Bring a dish",
    )
    defaults.update(kwargs)
    event = Event.objects.create(slug=slug, **defaults)
    slot = Slot.objects.create(event=event, label="Dessert", capacity=capacity, waitlist_enabled=waitlist)
    return event, slot


def signup(event, slot, email="a@example.test", name="Ann", key=None, **kwargs):
    return services.register(
        event=event,
        slot_key=str(slot.key),
        name=name,
        email=email,
        consent=True,
        submission_key=key or uuid.uuid4(),
        **kwargs,
    )


def prague(*args):
    return datetime(*args, tzinfo=PRAGUE)


class FlakyBackend:
    """Fails transiently the first ``fail_times`` sends."""

    fail_times = 1
    calls = 0
    sent = []

    def send(self, message):
        FlakyBackend.calls += 1
        if FlakyBackend.calls <= FlakyBackend.fail_times:
            raise TransientSendError("Brevo HTTP 503: unavailable")
        FlakyBackend.sent.append(message)
        return f"msg-{FlakyBackend.calls}"


class RejectingBackend:
    def send(self, message):
        raise PermanentSendError(f"Brevo HTTP 400: invalid email {message.to}")


__all__ = ["SinkBackend"]
