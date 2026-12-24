"""Send alerts and email on time while the site is awake.

The free host puts the site to sleep when nobody uses it, so the external timer
(/tasks/tick/) still has to wake it. Once awake, this thread keeps to the minute.
On an always-on plan it needs no outside timer.
"""
import logging
import threading

from django.db import connections
from django.utils import timezone

logger = logging.getLogger(__name__)
# Scheduled alerts still go out on the minute; this is only how often to look for anything else.
# Neon sleeps after 5 idle minutes and its free plan covers about 400 waking hours a month, so leave it room to rest.
CHECK_EVERY = 900
_wake = threading.Event()
_started = False


def nudge():
    """An alert was added or changed: work out again how long to wait."""
    _wake.set()


def check():
    """Do what is due and return the seconds until the next look."""
    from events.notifications import run_scheduler

    from .models import ScheduledAlert

    now = timezone.now()
    run_scheduler(now, cleanup=False)
    upcoming = ScheduledAlert.objects.filter(paused=False, next_at__gt=now).order_by("next_at").first()
    wait = (upcoming.next_at - timezone.now()).total_seconds() if upcoming else CHECK_EVERY
    return min(max(wait, 1), CHECK_EVERY)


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
