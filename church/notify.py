"""Tell the right volunteers that a form came in. The email is only a pointer: it never contains
the message or who wrote it, so private words stay behind the sign-in."""
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections
from django.utils import timezone
from django.utils.html import format_html

from bicf.gate import too_many

READERS = {"contact": ("Contact inbox", "contact message", "contactmessage"),
           "prayer": ("Prayer team", "prayer request", "prayerrequest")}


def readers(kind):
    """Addresses of the volunteers with this inbox, or the site administrators if nobody has it yet."""
    people = get_user_model().objects.filter(is_active=True).exclude(email="")
    team = people.filter(groups__name=READERS[kind][0])
    return sorted({p.email.lower() for p in (team if team.exists() else people.filter(is_superuser=True))})


def new_entry(kind, entry):
    from bulletin.mail import executor

    executor.submit(send, kind)


def send(kind):
    from django.urls import reverse
    from events import conf, notifications

    try:
        if not conf.live_email() or too_many("form-notice:" + kind, 20, 24 * 60 * 60):
            return
        _, what, model = READERS[kind]
        link = settings.SITE_URL + reverse(f"wagtailsnippets_church_{model}:list")
        text = f"A new {what} is waiting on the BICF website.\n\nSign in to read it:\n{link}"
        html = format_html('<p>A new {} is waiting on the BICF website.</p><p><a href="{}">Sign in to read it</a></p>',
                           what, link)
        backend = notifications.get_backend()
        for address in readers(kind):
            if not conf.delivers_to(address) or notifications.allowance_left(timezone.now()) <= 0:
                continue
            try:
                backend.send_live(notifications.Message(to=address, subject=f"New {what} on the BICF website",
                                                        text=text, html=html, tag="bicf-inbox", delivery_id=str(uuid4())))
            except (notifications.TransientSendError, notifications.PermanentSendError):
                continue  # the message itself is safe in the inbox
    finally:
        connections.close_all()
