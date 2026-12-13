"""Automatic retention for the staging pilot: preview by default, delete only on staging.

Rules (``now`` is the run time; "after N days" means deleted once ``now >= start + N days``):

* Bookings, with their answers and email records: N = ``registration_days(event)`` after the
  event ends (``effective_ends_at``), or after the response deadline (``closes_at``) for
  standalone forms. A canceled event is never cleared earlier. Bookings with an email still
  pending or sending are kept, with that email, until a later run.
* Finished email records: 30 days after ``sent_at`` (sent) or ``updated_at`` (failed, skipped).
* Contact messages: 90 days after ``resolved_at``. Open messages are never deleted.
* Prayer requests: 30 days after ``created_at``.
* Account requests: 30 days after the request, together with the unused account, but only if
  the account is still exactly as requested (checked under lock with ``request_problem``).
* PrivacyLog rows: 90 days.

Every delete runs in small transactions that lock and re-check the rows, so runs can overlap,
stop half way or repeat safely. Locked queries never use joins (Postgres refuses FOR UPDATE on
the nullable side of an outer join). Applied runs record only counts in PrivacyLog.

Model imports live inside functions so ``events.privacy`` can import ``registration_days``
without an import cycle.
"""

import os
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import ProtectedError, Q, RestrictedError
from django.utils import timezone

DEFAULT_REGISTRATION_DAYS = 90
NOTIFICATION_DAYS = 30
CONTACT_DAYS = 90
PRAYER_DAYS = 30
REQUEST_DAYS = 30
LOG_DAYS = 90
MIN_REGISTRATION_DAYS = 1  # Event.retention_days validator minimum; 0/None fall back to the default
BATCH = 200
KEYS = ("registrations", "notifications", "contacts", "prayers", "requests", "logs")
STAGING_HOST = "bicf-staging.onrender.com"


class CleanupNotAllowed(RuntimeError):
    """Raised when deletion is requested outside staging."""


def deletion_allowed():
    """The one gate for every deleting run: STAGING, and on Render only the staging service."""
    if not getattr(settings, "STAGING", False):
        return False
    return not os.getenv("RENDER") or getattr(settings, "HOST", None) == STAGING_HOST


def registration_days(event):
    return getattr(event, "retention_days", None) or DEFAULT_REGISTRATION_DAYS


def registrations_expire_at(event):
    anchor = event.closes_at if event.standalone else event.effective_ends_at
    return anchor + timedelta(days=registration_days(event))


# ---------------------------------------------------------------- querysets

def _in_flight():
    from events.models import Notification

    return (Notification.Status.PENDING, Notification.Status.SENDING)


def _expired_event_ids(now):
    """Events whose bookings are past retention. A cheap SQL superset, then the exact rule in Python."""
    from events.models import Event, Registration

    edge = now - timedelta(days=MIN_REGISTRATION_DAYS)
    candidates = Event.objects.filter(pk__in=Registration.objects.values("event_id")).filter(
        Q(starts_at__lte=edge) | Q(ends_at__lte=edge) | Q(registration_closes_at__lte=edge)).order_by("pk")
    return [e.pk for e in candidates if registrations_expire_at(e) <= now]


def _bookings(event_ids):
    """Bookings of these events with no email still queued or sending."""
    from events.models import Notification, Registration

    # registration_id is nullable: keep NULLs out of the NOT IN subquery or it matches nothing.
    busy = Notification.objects.filter(status__in=_in_flight(), registration_id__isnull=False)
    return Registration.objects.filter(event_id__in=event_ids).exclude(pk__in=busy.values("registration_id"))


def _expired_notifications(now):
    from events.models import Notification

    S, cut = Notification.Status, now - timedelta(days=NOTIFICATION_DAYS)
    return Notification.objects.filter(
        Q(status=S.SENT, sent_at__lte=cut)
        | Q(status=S.SENT, sent_at__isnull=True, updated_at__lte=cut)
        | Q(status__in=(S.FAILED, S.SKIPPED), updated_at__lte=cut))


def _contacts(now):
    from church.models import ContactMessage

    return ContactMessage.objects.filter(resolved_at__isnull=False,
                                        resolved_at__lte=now - timedelta(days=CONTACT_DAYS))


def _prayers(now):
    from church.models import PrayerRequest

    return PrayerRequest.objects.filter(created_at__lte=now - timedelta(days=PRAYER_DAYS))


def _old_requests(now):
    from .models import PendingRequest

    return PendingRequest.objects.filter(created_at__lte=now - timedelta(days=REQUEST_DAYS))


def _logs(now):
    from .models import PrivacyLog

    return PrivacyLog.objects.filter(created_at__lte=now - timedelta(days=LOG_DAYS))


def request_kept(pending, user):
    """True unless this is a fresh, untouched request account that is safe to delete."""
    from .accounts import request_problem

    return bool(request_problem(pending, user))


# ---------------------------------------------------------------- preview

def _preview(now):
    from django.contrib.auth import get_user_model
    from events.models import Notification

    bookings = _bookings(_expired_event_ids(now))
    booking_ids = bookings.values("pk")
    # Finished emails not already counted with their booking.
    other = _expired_notifications(now).filter(
        Q(registration_id__isnull=True) | ~Q(registration_id__in=booking_ids))
    requests = 0
    pending = list(_old_requests(now).order_by("pk"))
    users = get_user_model()._default_manager.in_bulk([p.user_id for p in pending])
    for p in pending:
        user = users.get(p.user_id)
        requests += bool(user and not request_kept(p, user))
    return {
        "registrations": bookings.count(),
        "notifications": Notification.objects.filter(registration_id__in=booking_ids).count() + other.count(),
        "contacts": _contacts(now).count(),
        "prayers": _prayers(now).count(),
        "requests": requests,
        "logs": _logs(now).count(),
    }


# ---------------------------------------------------------------- apply

def _delete_batches(queryset):
    """Lock and delete matching rows BATCH at a time. Rows are re-checked by the locked query."""
    total = 0
    while True:
        with transaction.atomic():
            ids = list(queryset.select_for_update().order_by("pk").values_list("pk", flat=True)[:BATCH])
            if not ids:
                return total
            queryset.model._default_manager.filter(pk__in=ids).delete()
            total += len(ids)


def _delete_bookings(now):
    from events.models import Answer, Event, Notification, Registration

    registrations = notifications = 0
    for event_id in _expired_event_ids(now):
        last = 0
        while True:
            with transaction.atomic():
                # Same lock as the builder: blocks retention edits, still lets signups insert.
                event = Event.objects.select_for_update(no_key=True).filter(pk=event_id).first()
                if event is None or registrations_expire_at(event) > now:
                    break
                ids = list(_bookings([event_id]).filter(pk__gt=last).select_for_update()
                           .order_by("pk").values_list("pk", flat=True)[:BATCH])
                if not ids:
                    break
                last = ids[-1]
                # New emails for these bookings now wait on our row locks. An email the sender has
                # claimed (locked) or that is queued/sending keeps its booking for a later run.
                outbox = list(Notification.objects.filter(registration_id__in=ids)
                              .values_list("pk", "registration_id", "status"))
                free = set(Notification.objects.select_for_update(skip_locked=True)
                           .filter(registration_id__in=ids).values_list("pk", flat=True))
                busy = {rid for pk, rid, status in outbox if status in _in_flight() or pk not in free}
                ids = [i for i in ids if i not in busy]
                if not ids:
                    continue
                Answer.objects.filter(registration_id__in=ids).delete()
                notifications += Notification.objects.filter(registration_id__in=ids).delete()[1].get(
                    Notification._meta.label, 0)
                registrations += Registration.objects.filter(pk__in=ids).delete()[1].get(
                    Registration._meta.label, 0)
    return registrations, notifications


def _delete_requests(now):
    from django.contrib.auth import get_user_model

    User, deleted, last = get_user_model(), 0, 0
    while True:
        ids = list(_old_requests(now).filter(pk__gt=last).order_by("pk").values_list("pk", flat=True)[:BATCH])
        if not ids:
            return deleted
        last = ids[-1]
        for pk in ids:
            try:
                with transaction.atomic():
                    # Same lock order as approve/reject: request, then account.
                    pending = _old_requests(now).select_for_update().filter(pk=pk).first()
                    if pending is None:
                        continue
                    user = User._default_manager.select_for_update().filter(pk=pending.user_id).first()
                    if user is None or request_kept(pending, user):
                        continue
                    user.delete()  # cascades to the request
            except (ProtectedError, RestrictedError):
                continue  # something else now refers to the account: keep it
            deleted += 1


def _apply(now):
    from .models import PrivacyLog

    registrations, booking_notifications = _delete_bookings(now)
    counts = {
        "registrations": registrations,
        "notifications": booking_notifications + _delete_batches(_expired_notifications(now)),
        "contacts": _delete_batches(_contacts(now)),
        "prayers": _delete_batches(_prayers(now)),
        "requests": _delete_requests(now),
        "logs": _delete_batches(_logs(now)),
    }
    if any(counts.values()):
        PrivacyLog.objects.create(action="cleanup", actor=None, counts=counts)
    return counts


def cleanup(*, now=None, apply=False):
    """Counts of what retention removes now. Deletes only with ``apply=True`` on staging."""
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    if not apply:
        counts = _preview(now)
    elif not deletion_allowed():
        raise CleanupNotAllowed("Retention cleanup only deletes on staging. Nothing was changed.")
    else:
        counts = _apply(now)
    return {key: int(counts[key]) for key in KEYS}


def automatic_cleanup(*, now=None, startup=False):
    """Scheduler tick and startup fallback. Returns None, touching nothing, when not allowed.

    Startup runs only on the staging hostname itself. An empty check is still logged so the
    dashboard shows when retention last ran.
    """
    if not deletion_allowed() or (startup and getattr(settings, "HOST", None) != STAGING_HOST):
        return None
    from .models import PrivacyLog

    counts = cleanup(now=now, apply=True)
    if not any(counts.values()):
        PrivacyLog.objects.create(action="checked", counts=counts)
    return counts
