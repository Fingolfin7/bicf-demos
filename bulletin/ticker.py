"""Send alerts and email on time while the site is awake.

The free host puts the site to sleep when nobody uses it, so the external timer
(/tasks/tick/) still has to wake it. Once awake, this thread keeps to the minute.
On an always-on plan it needs no outside timer.
"""
import logging
import threading

from django.db import connections
from django.db.models import Min
from django.utils import timezone

logger = logging.getLogger(__name__)
# Anything with a known time is done on time (see next_due); this is only how often to look for the rest.
# Every look keeps the free Neon database awake for 5 minutes, and it may be awake about 400 hours a month.
CHECK_EVERY = 3600
_wake = threading.Event()
_started = False


def nudge():
    """Something was added, changed or needs another try: work out again how long to wait."""
    _wake.set()


def check():
    """Do what is due and return the seconds until the next look."""
    from events.notifications import run_scheduler

    now = timezone.now()
    run_scheduler(now, cleanup=False)
    due = next_due(now)
    wait = (due - timezone.now()).total_seconds() if due else CHECK_EVERY
    return min(max(wait, 1), CHECK_EVERY)


def next_due(now):
    """When the next alert, email retry or waitlist deadline is, or None."""
    from events.models import Notification, Registration

    from .models import ScheduledAlert

    times = [rows.filter(**{field + "__gt": now}).aggregate(at=Min(field))["at"] for rows, field in (
        (ScheduledAlert.objects.filter(paused=False), "next_at"),
        (Notification.objects.filter(status=Notification.Status.PENDING), "next_attempt_at"),
        (Notification.objects.filter(status=Notification.Status.SENDING), "locked_until"),
        (Registration.objects.filter(status=Registration.Status.OFFERED), "offer_expires_at"),
    )]
    return min(filter(None, times), default=None)


def _loop():
    wait = 20  # let the site finish starting
    while True:
        _wake.wait(wait)
        _wake.clear()
        try:
            wait = check()
        except Exception:
            logger.exception("Background check failed")
            wait = CHECK_EVERY
        finally:
            connections.close_all()


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, name="bicf-ticker", daemon=True).start()
