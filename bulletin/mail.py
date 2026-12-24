"""Updates by email, for people who asked for them.

Nobody is subscribed until they open the link we send to the address they typed, so the form
can't sign up somebody else. The choices travel encrypted inside that link: nothing is stored
about an address until its owner confirms. Every email carries an unsubscribe link.
"""
import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import connections
from django.db.models import F
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.html import escape, format_html, linebreaks

from bicf.gate import too_many
from church.models import NewsletterPage
from events import conf, notifications

from .models import Announcement, EmailPreference

executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bulletin-mail")
CATEGORIES = ("news", "events", "newsletters")
CONFIRM_AGE = 3 * 24 * 60 * 60
# Announcements never use up the whole day's allowance: booking emails matter more.
KEEP_FOR_SIGNUPS = 30


# ---------------------------------------------------------------- subscribing


def _box():
    secret = hashlib.sha256(b"bicf-subscribe:" + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(secret))


def make_link(email, choices):
    data = json.dumps([email, [c for c in CATEGORIES if choices.get(c)]])
    return settings.SITE_URL + reverse("bulletin:confirm", args=[_box().encrypt(data.encode()).decode()])


def read_link(token):
    """(email, choices) from a link sent in the last three days, or None."""
    try:
        email, chosen = json.loads(_box().decrypt(token.encode(), ttl=CONFIRM_AGE))
    except (InvalidToken, ValueError, TypeError):
        return None
    return email, {c: c in chosen for c in CATEGORIES}


def ask_to_confirm(email, choices):
    """Send the confirmation email. Returns a problem to show, or ""."""
    if not conf.live_email():
        return "Email is switched off on this copy of the site."
    if not conf.delivers_to(email):
        return "This address can’t receive email. Check it for typing mistakes."
    digest = salted_hmac("bulletin.subscribe", email).hexdigest()
    # The same answer whether or not the address is already subscribed.
    if too_many("subscribe:" + digest, 3, 60 * 60):
        return "We already sent a few emails to this address. Check your spam folder, or try again in an hour."
    if too_many("subscribe:all", 40, 24 * 60 * 60) or notifications.allowance_left(timezone.now()) <= 0:
        return "We can’t send more emails today. Please try again tomorrow."
    link = make_link(email, choices)
    text = ("Hello,\n\nPlease confirm that you want updates from BICF at this address:\n\n"
            f"{link}\n\nThe link works for three days. If this wasn’t you, ignore this email and you won’t hear from us.")
    html = format_html('<p>Hello,</p><p>Please confirm that you want updates from BICF at this address.</p>'
                       '<p><a href="{}">Confirm my email updates</a></p><p>The link works for three days. '
                       'If this wasn’t you, ignore this email and you won’t hear from us.</p>', link)
    backend = notifications.get_backend()
    try:
        backend.send_live(notifications.Message(to=email, subject="Confirm your email updates from BICF", text=text,
                                                html=html, tag="bicf-subscribe", delivery_id=str(uuid4())))
    except (notifications.TransientSendError, notifications.PermanentSendError):
        return "We couldn’t send the email just now. Please try again later."
    return ""


def subscribe(email, choices):
    preference, _ = EmailPreference.objects.update_or_create(email=email, defaults=choices)
    return preference


# ---------------------------------------------------------------- sending


def message(notice, preference):
    url = settings.SITE_URL + reverse("bulletin:updates") + f"#notice-{notice.pk}"
    if notice.reading_id:
        url = settings.SITE_URL + reverse("bulletin:story", args=[notice.reading_id])
    stop = settings.SITE_URL + reverse("bulletin:unsubscribe", args=[preference.token])
    body = f"{notice.message}\n\nRead more\n{url}\n\nUnsubscribe or change what you get\n{stop}"
    html = linebreaks(escape(notice.message)) + format_html(
        '<p><a href="{}">Read more</a></p><p><a href="{}">Unsubscribe or change what you get</a></p>', url, stop)
    return notifications.Message(to=preference.email, subject=notice.title, text=body, html=html,
                                 tag="bicf-announcement", delivery_id=str(uuid4()), unsubscribe=stop)


def category_of(notice):
    if notice.event_id or notice.event_page_id:
        return "events"
    if notice.reading_id and isinstance(notice.reading.specific, NewsletterPage):
        return "newsletters"
    return "news"


def _send(backend, note):
    for attempt in range(2):  # the delivery id stops a retry from arriving twice
        try:
            backend.send_live(note)
            return True
        except notifications.TransientSendError:
            continue
        except notifications.PermanentSendError:
            break
    return False


def deliver(notice):
    if not conf.live_email():
        return "Email is switched off"
    people = EmailPreference.objects.filter(updated__lte=notice.published, **{category_of(notice): True})
    keys = list(people.order_by("pk").values_list("pk", flat=True))
    if not keys:
        return "No subscribers"
    room = max(0, notifications.allowance_left(timezone.now()) - KEEP_FOR_SIGNUPS)
    backend = notifications.get_backend()
    sent = failed = 0
    for pk in keys[:room]:
        preference = people.filter(pk=pk).first()  # they may have unsubscribed a moment ago
        if preference is None:
            continue
        if _send(backend, message(notice, preference)):
            sent += 1
            Announcement.objects.filter(pk=notice.pk).update(emails_sent=F("emails_sent") + 1)
        else:
            failed += 1
    results = [f"{sent} sent"]
    if failed:
        results.append(f"{failed} failed")
    if len(keys) > room:
        results.append(f"{len(keys) - room} not sent, daily email limit reached")
    return ", ".join(results)


def broadcast(pk):
    notices = Announcement.objects.filter(pk=pk)
    try:
        notices.update(email_delivery=deliver(notices.get()))
    except Exception:
        notices.update(email_delivery="Email failed. Check configuration before sending another notice.")
    finally:
        connections.close_all()
