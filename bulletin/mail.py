"""Staging announcement emails. Never take a delivery address from a public form."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import connections
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape, format_html, linebreaks

from events import inbox, notifications
from church.models import NewsletterPage
from .models import Announcement, EmailPreference

executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bulletin-mail")


def expire_previews():
    EmailPreference.objects.filter(owner=None, updated__lt=timezone.now() - timedelta(days=14)).delete()


def message(notice, target=None, token=None):
    url = settings.SITE_URL + reverse("bulletin:updates") + f"#notice-{notice.pk}"
    if notice.reading_id:
        url = settings.SITE_URL + reverse("bulletin:story", args=[notice.reading_id])
    stop = settings.SITE_URL + (reverse("bulletin:unsubscribe", args=[token]) if token else
                               reverse("bulletin:details") + "#email")
    body = f"{notice.message}\n\nRead the announcement\n{url}\n\nUnsubscribe\n{stop}"
    html = linebreaks(escape(notice.message)) + format_html(
        '<p><a href="{}">Read the announcement</a></p><p><a href="{}">Unsubscribe</a></p>', url, stop)
    return notifications.Message(
        to=target or "preview@example.test", subject="[BICF staging] " + notice.title,
        text=body, html=html, tag="bicf-announcement", delivery_id=str(uuid4()),
    )


def deliver(notice):
    expire_previews()
    category = "events" if notice.event_id else "news"
    if notice.reading_id and isinstance(notice.reading.specific, NewsletterPage):
        category = "newsletters"
    subscribers = EmailPreference.objects.filter(updated__lte=notice.published, **{category: True})
    backend = notifications.get_backend()
    results = []
    # Validate just one anonymized sample regardless of the number of demo visitors.
    previews = subscribers.filter(owner=None).count()
    if previews:
        try:
            backend.send(message(notice))
            results.append(f"{previews} simulated")
        except (notifications.TransientSendError, notifications.PermanentSendError):
            results.append("Sandbox failed")
    owner = subscribers.filter(owner__isnull=False).select_related("owner").first()
    if owner:
        target = inbox.recipient()
        if (target and inbox.allowed(owner.owner) and isinstance(backend, notifications.BrevoBackend)
                and backend.sender_email == target and subscribers.filter(pk=owner.pk).exists()):
            payload = backend.payload(message(notice, target, owner.token))
            payload["headers"].pop("X-Sib-Sandbox")
            backend._post(payload)
            results.append("Owner accepted")
        else:
            results.append("Owner unavailable")
    return ", ".join(results) or "No subscribers"


def broadcast(pk):
    notices = Announcement.objects.filter(pk=pk)
    try:
        notices.update(email_delivery=deliver(notices.get()))
    except Exception:
        notices.update(email_delivery="Email failed. Check configuration before sending another notice.")
    finally:
        connections.close_all()
