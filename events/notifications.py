"""Outbox delivery.

With EVENTS_LIVE_EMAIL on, signup email goes to the address the person gave. Without it,
and always for reserved test addresses, Brevo only checks the message in its sandbox.
"""

import base64
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

import requests
from django.db import transaction
from django.db.models import F, Q, Sum
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import escape, linebreaks, urlize
from django.utils.module_loading import import_string

from . import conf, ics, inbox, tokens
from .models import Notification, Registration

logger = logging.getLogger(__name__)

N = Notification.Status
K = Notification.Kind
R = Registration.Status

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
LEASE = timedelta(minutes=5)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


class TransientSendError(Exception):
    pass


class PermanentSendError(Exception):
    pass


class SendLater(Exception):
    """Today's email allowance is used up. Wait without counting a failed attempt."""


@dataclass
class Message:
    to: str
    subject: str
    text: str
    html: str
    tag: str
    attachments: list = field(default_factory=list)  # [(filename, bytes)]
    delivery_id: str = ""
    unsubscribe: str = ""  # address shown by mail programs as an Unsubscribe button


# ---------------------------------------------------------------- backends


class SinkBackend:
    """Used when Brevo is not configured. Keeps messages in memory; logs no addresses."""

    outbox = []

    def send(self, message):
        if conf.get("STAGING", False):
            return "sandbox-local"
        SinkBackend.outbox.append(message)
        del SinkBackend.outbox[:-200]  # bounded; this is a development aid only
        logger.info("Email sink: kept %r (%s) without sending", message.subject, message.tag)
        return f"sink-{len(SinkBackend.outbox)}"


class BrevoBackend:
    """``send`` stays in the sandbox. Only ``send_live`` and the owner test reach an inbox."""

    def __init__(self, api_key, sender_email, sender_name="BICF"):
        self.api_key = api_key
        self.sender_email = sender_email
        self.sender_name = sender_name

    def payload(self, message):
        data = {
            "sender": {"email": self.sender_email, "name": self.sender_name},
            "to": [{"email": message.to}],
            "subject": message.subject,
            "textContent": message.text,
            "htmlContent": message.html,
            "tags": [message.tag],
            "headers": {"X-Sib-Sandbox": "drop"},
        }
        if message.delivery_id:
            data["headers"]["idempotencyKey"] = message.delivery_id
        if message.unsubscribe:
            data["headers"]["List-Unsubscribe"] = f"<{message.unsubscribe}>"
        if message.attachments:
            data["attachment"] = [
                {"name": name, "content": base64.b64encode(content).decode("ascii")}
                for name, content in message.attachments
            ]
        return data

    def send(self, message):
        return self._post(self.payload(message))

    def send_live(self, message):
        if not conf.delivers_to(message.to):
            raise PermanentSendError("Real email is switched off for this address.")
        data = self.payload(message)
        data["headers"].pop("X-Sib-Sandbox")
        return self._post(data)

    def send_inbox_test(self, notification):
        target = inbox.recipient()
        reg = notification.registration
        if not (target and target == self.sender_email and reg and reg.inbox_test
                and notification.event_id == reg.event_id and notification.event.is_sample
                and notification.kind in (K.CONFIRMATION, K.CANCELLATION)
                and reg.email == f"preview-{reg.submission_key.hex}@example.test"
                and reg.name == "Sample attendee"):
            raise PermanentSendError("Private inbox test is not enabled for this booking.")
        data = self.payload(render(notification))
        # Construct the only permitted destination here, ignoring both address fields.
        data["to"] = [{"email": target}]
        data["subject"] = "[BICF test] " + data["subject"]
        data["headers"].pop("X-Sib-Sandbox")
        return self._post(data)

    def _post(self, data):
        try:
            response = requests.post(
                BREVO_URL,
                json=data,
                headers={"api-key": self.api_key, "accept": "application/json"},
                timeout=15, allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise TransientSendError(f"Network error: {type(exc).__name__}") from None
        if 200 <= response.status_code < 300:
            try:
                return str(response.json().get("messageId", ""))[:200]
            except ValueError:
                return ""
        detail = f"Brevo HTTP {response.status_code}"
        if response.status_code == 429 or response.status_code >= 500:
            raise TransientSendError(detail)
        raise PermanentSendError(detail)


def get_backend():
    path = conf.get("EVENTS_EMAIL_BACKEND")
    if path:
        return import_string(path)()
    key, sender = conf.get("BREVO_API_KEY"), conf.get("BREVO_SENDER_EMAIL")
    if key and sender:
        return BrevoBackend(key, sender, conf.get("BREVO_SENDER_NAME", "BICF"))
    return SinkBackend()


# ---------------------------------------------------------------- rendering

SUBJECTS = {
    K.CONFIRMATION: "You're registered: {title}",
    K.WAITLISTED: "You're on the waitlist: {title}",
    K.OFFER: "A place is available: {title}",
    K.OFFER_EXPIRED: "Your offered place has expired: {title}",
    K.CANCELLATION: "Registration canceled: {title}",
    K.REMINDER: "Reminder: {title}",
    K.EVENT_CHANGED: "Updated details: {title}",
    K.EVENT_CANCELED: "Canceled: {title}",
}


def still_relevant(n, now):
    """Decide at send time whether the notice still applies (e.g. no reminders after cancel)."""
    reg, event = n.registration, n.event
    if reg is None:
        return False
    if event.is_canceled and n.kind not in (K.CANCELLATION, K.EVENT_CANCELED):
        return False
    s = reg.status
    if n.kind == K.CONFIRMATION:
        return s == R.CONFIRMED
    if n.kind == K.WAITLISTED:
        return s == R.WAITLISTED
    if n.kind == K.OFFER:
        return s == R.OFFERED and reg.offer_expires_at and reg.offer_expires_at > now
    if n.kind == K.OFFER_EXPIRED:
        return s == R.EXPIRED
    if n.kind == K.CANCELLATION:
        return s == R.CANCELED
    if n.kind == K.REMINDER:
        return s == R.CONFIRMED and not event.standalone and not event.is_canceled and event.starts_at > now
    if n.kind == K.EVENT_CHANGED:
        return s in Registration.ACTIVE and not event.is_canceled
    if n.kind == K.EVENT_CANCELED:
        return s in Registration.ACTIVE and event.is_canceled
    return False


def _when(event):
    if event.standalone:
        return event.closes_at.astimezone(conf.local_tz()).strftime("%A %d %B %Y, %H:%M (Prague time)")
    start = event.local_starts_at
    day = f"{start.strftime('%A')} {start.day} {start.strftime('%B %Y')}"
    if event.all_day:
        text = day
    else:
        text = f"{day}, {start.strftime('%H:%M')}"
        end = event.local_ends_at
        if end:
            if end.date() == start.date():
                text += f"–{end.strftime('%H:%M')}"
            else:
                text += f" to {end.strftime('%A')} {end.day} {end.strftime('%B %Y')}, {end.strftime('%H:%M')}"
        text += " (Prague time)"
    if event.time_note:
        text += f" – {event.time_note}"
    return text


def greeting(name):
    """Anyone can type a name on a public form, so never pass a link on in our email."""
    name = " ".join((name or "").split())
    if not name or len(name) > 80 or re.search(r"[/@<>]|www\.|\w\.\w{2,}", name, re.I):
        return "there"
    return name


def allowance_left(now):
    """How many more real emails may go out today, counting signups and announcements together."""
    from bulletin.models import Announcement

    since = now - timedelta(days=1)
    announced = Announcement.objects.filter(published__gt=since).aggregate(n=Sum("emails_sent"))["n"] or 0
    return conf.daily_email_limit() - announced - Notification.objects.filter(live=True, sent_at__gt=since).count()


def check_allowance(address, now):
    recent = Notification.objects.filter(live=True, sent_at__gt=now - timedelta(days=1))
    if allowance_left(now) <= 0:
        raise SendLater("Waiting: today's email limit is used up.")
    if recent.filter(to_email__iexact=address).count() >= conf.daily_recipient_limit():
        raise SendLater("Waiting: this address already had many emails today.")


def render(n, *, sandbox=False):
    reg, event = n.registration, n.event
    base = conf.site_url()
    # Brevo validates the template, but should never receive a visitor's name,
    # address or a working capability link on the test account.
    def action_token(action):
        return "sandbox-preview" if sandbox else tokens.make(reg, action)

    context = {
        "n": None if sandbox else n,
        "event": event,
        "registration": {"name": "Sample attendee" if sandbox else greeting(reg.name),
                         "get_status_display": reg.get_status_display()},
        "slot": reg.slot,
        "when": _when(event),
        "event_url": ics.event_url(event),
        "calendar_url": base + f"/signup/{event.slug}/calendar.ics",
        "google_calendar_url": ics.google_calendar_url(event),
        "cancel_url": base + f"/signup/cancel/{action_token(tokens.CANCEL)}/",
        "offer_url": base + f"/signup/offer/{action_token(tokens.OFFER)}/",
        "offer_expires": reg.offer_expires_at.astimezone(conf.local_tz()) if reg.offer_expires_at else None,
    }
    text = render_to_string(f"events/email/{n.kind}.txt", context).strip() + "\n"
    html = (
        '<div style="font-family:Arial,sans-serif;font-size:16px;line-height:1.5">'
        + urlize(linebreaks(escape(text)))
        + "</div>"
    )
    attachments = []
    if not event.standalone and n.kind in (K.CONFIRMATION, K.EVENT_CHANGED, K.REMINDER, K.EVENT_CANCELED):
        attachments.append(("event.ics", ics.build_ics(event).encode("utf-8")))
    return Message(
        to="signup@example.test" if sandbox else n.to_email,
        subject=SUBJECTS[n.kind].format(title=event.title),
        text=text,
        html=html,
        tag=f"bicf-{n.kind}",
        attachments=attachments,
        delivery_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{base}/outbox/{n.pk}/{n.dedup_key}")),
    )


# ---------------------------------------------------------------- processing


def _redact(text):
    return _EMAIL_RE.sub("[email]", text or "")[:500]


def _claim(limit, ids=None, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        qs = Notification.objects.filter(
            Q(status=N.PENDING, next_attempt_at__lte=now)
            | Q(status=N.SENDING, locked_until__lt=now)
        )
        if ids is not None:
            qs = qs.filter(pk__in=ids)
        claimed = list(
            qs.select_for_update(skip_locked=True).order_by("next_attempt_at", "id").values_list("pk", flat=True)[:limit]
        )
        Notification.objects.filter(pk__in=claimed).update(
            status=N.SENDING, locked_until=now + LEASE, attempts=F("attempts") + 1
        )
    return claimed


def backoff(attempts):
    return timedelta(seconds=min(60 * 2 ** max(attempts - 1, 0), 6 * 3600))


def _deliver(pk, backend, now):
    n = Notification.objects.select_related("event", "registration__slot").get(pk=pk)
    mine = Notification.objects.filter(pk=pk, status=N.SENDING)
    if not still_relevant(n, now):
        mine.update(status=N.SKIPPED, locked_until=None, updated_at=timezone.now(), last_error="No longer applicable")
        return "skipped"
    live = False
    try:
        if n.registration and n.registration.inbox_test and n.kind in (K.CONFIRMATION, K.CANCELLATION):
            if not isinstance(backend, BrevoBackend):
                raise PermanentSendError("Private inbox test requires Brevo.")
            provider_id = backend.send_inbox_test(n)
            live = True
        elif isinstance(backend, BrevoBackend) and conf.delivers_to(n.to_email):
            check_allowance(n.to_email, now)
            provider_id = backend.send_live(render(n))
            live = True
        else:
            message = render(n, sandbox=isinstance(backend, BrevoBackend))
            provider_id = backend.send(message)
    except SendLater as exc:
        mine.update(status=N.PENDING, locked_until=None, next_attempt_at=now + timedelta(hours=1),
                    attempts=max(n.attempts - 1, 0), last_error=str(exc))
        return "retry"
    except PermanentSendError as exc:
        mine.update(status=N.FAILED, locked_until=None, updated_at=timezone.now(), last_error=_redact(str(exc)))
        logger.warning("Notification %s failed permanently", pk)
        return "failed"
    except Exception as exc:  # transient or unexpected: retry with backoff
        error = _redact(str(exc) or type(exc).__name__)
        if n.attempts >= conf.max_attempts():
            mine.update(status=N.FAILED, locked_until=None, updated_at=timezone.now(), last_error=error)
            logger.warning("Notification %s failed after %s attempts", pk, n.attempts)
            return "failed"
        mine.update(
            status=N.PENDING,
            locked_until=None,
            next_attempt_at=now + backoff(n.attempts),
            last_error=error,
        )
        logger.info("Notification %s will be retried", pk)
        return "retry"
    mine.update(
        status=N.SENT,
        live=live,
        sent_at=timezone.now(),
        locked_until=None,
        provider_message_id=provider_id or "",
        last_error="",
    )
    return "sent"


def process_outbox(limit=100, ids=None, now=None, backend=None):
    now = now or timezone.now()
    backend = backend or get_backend()
    stats = {"sent": 0, "retry": 0, "failed": 0, "skipped": 0}
    for _ in range(limit):
        claimed = _claim(1, ids=ids, now=now)
        if not claimed:
            break
        stats[_deliver(claimed[0], backend, now)] += 1
        if ids is not None and len(ids) == 1:
            break
    return stats


def retry(queryset):
    """Organizer action: resend failed notifications."""
    return queryset.filter(status=N.FAILED).update(
        status=N.PENDING, attempts=0, next_attempt_at=timezone.now(), last_error=""
    )


def run_scheduler(now=None, cleanup=True):
    """One scheduler tick: waitlist offers/expiry, reminders, phone alerts, then delivery."""
    from . import services

    now = now or timezone.now()
    offers = services.refresh_all_waitlists(now)
    reminders = services.queue_reminders(now)
    from bulletin import alerts
    alerts.run_due(now)
    stats = process_outbox(now=now)
    if not cleanup:
        return {"offers": offers, "reminders": reminders, **stats}
    from staging.retention import automatic_cleanup
    automatic_cleanup(now=now)  # skipped unless deletion is allowed here
    return {"offers": offers, "reminders": reminders, **stats}
