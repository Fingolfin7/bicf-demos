"""Registration rules. Every capacity decision runs inside a transaction holding a
row lock on the slot, so concurrent requests cannot overbook (PostgreSQL)."""

import logging
from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import conf, privacy
from .models import Answer, Event, Notification, Registration, Slot

logger = logging.getLogger(__name__)

R = Registration.Status
K = Notification.Kind


class RegistrationError(Exception):
    """User-facing problem; message is safe to display."""


class RegistrationClosed(RegistrationError):
    pass


class SlotFull(RegistrationError):
    pass


class StaleNotice(RegistrationError):
    """The sheet, its questions or its privacy notice changed after the form was loaded."""


@dataclass
class Result:
    registration: Registration
    created: bool
    duplicate: bool = False


# ---------------------------------------------------------------- outbox


def enqueue(kind, registration=None, *, event=None, dedup_key=None, to_email=None):
    """Insert an outbox row in the current transaction (idempotent via dedup_key)."""
    event = event or registration.event
    dedup_key = dedup_key or f"{kind}:{registration.pk}"
    notification, created = Notification.objects.get_or_create(
        dedup_key=dedup_key,
        defaults={
            "event": event,
            "registration": registration,
            "kind": kind,
            "to_email": to_email or registration.email,
        },
    )
    if created and conf.send_on_commit():
        transaction.on_commit(lambda: _send_soon(notification.pk))
    return notification


def _send_soon(pk):
    from .notifications import process_outbox

    try:
        if process_outbox(ids=[pk])["retry"]:
            from bulletin import ticker
            ticker.nudge()  # it was waiting for something later
    except Exception:  # never break the user's request; the scheduler retries
        logger.exception("Immediate send failed for notification %s", pk)


# ---------------------------------------------------------------- capacity


def _lock_slot(slot_id):
    # Lock only the slot row (not the joined event) to avoid lock-order deadlocks with event edits.
    return Slot.objects.select_for_update(of=("self",)).select_related("event").get(pk=slot_id)


def held_count(slot):
    return slot.registrations.filter(status__in=Registration.HOLDING).count()


def _expire_offers(slot, now):
    expired = list(
        slot.registrations.filter(status=R.OFFERED, offer_expires_at__lte=now)
    )
    for reg in expired:
        reg.status = R.EXPIRED
        reg.save(update_fields=["status", "updated_at"])
        enqueue(K.OFFER_EXPIRED, reg)
    return len(expired)


def _fill_from_waitlist(slot, now):
    """Offer freed places to the oldest waitlisted people. Caller holds the slot lock."""
    _expire_offers(slot, now)
    event = slot.event
    if not slot.is_active or not event.is_published or event.is_canceled or event.starts_at <= now:
        return []
    free = slot.capacity - held_count(slot)
    if free <= 0:
        return []
    expires = min(now + timedelta(hours=conf.offer_hours()), event.starts_at)
    offered = []
    for reg in slot.registrations.filter(status=R.WAITLISTED).order_by("created_at", "id")[:free]:
        reg.status = R.OFFERED
        reg.offered_at = now
        reg.offer_expires_at = expires
        reg.save(update_fields=["status", "offered_at", "offer_expires_at", "updated_at"])
        enqueue(K.OFFER, reg)
        offered.append(reg)
    return offered


def refresh_slot(slot_id, now=None):
    """Expire stale offers and offer free places for one slot."""
    now = now or timezone.now()
    with transaction.atomic():
        slot = _lock_slot(slot_id)
        return _fill_from_waitlist(slot, now)


def refresh_all_waitlists(now=None):
    now = now or timezone.now()
    slot_ids = (
        Registration.objects.filter(status__in=[R.WAITLISTED, R.OFFERED])
        .values_list("slot_id", flat=True)
        .distinct()
    )
    count = 0
    for slot_id in list(slot_ids):
        count += len(refresh_slot(slot_id, now))
    return count


def availability(event):
    """Public, PII-free slot availability."""
    out = []
    for slot in event.slots.filter(is_active=True):
        held = held_count(slot)
        waiting = slot.registrations.filter(status=R.WAITLISTED).count()
        out.append(
            {
                "slot": slot,
                "key": str(slot.key),
                "label": slot.label,
                "note": slot.note,
                "capacity": slot.capacity,
                "remaining": max(slot.capacity - held, 0),
                "full": held >= slot.capacity,
                "waitlist_enabled": slot.waitlist_enabled,
                "waiting": waiting,
            }
        )
    return out


# ---------------------------------------------------------------- register


def _snapshot_answers(reg, answers):
    questions = list(reg.event.questions.filter(is_active=True))
    expected = {str(q.key) for q in questions}
    if answers is None:
        answers = {k: "" for k in expected}
    if set(answers) != expected:
        raise RegistrationError("This form has changed. Reload it and check the questions.")
    rows = []
    for q in questions:
        value = answers[str(q.key)]
        if (q.required and (not value or (q.kind == "checkbox" and value != "yes"))) or (
            q.kind == "select" and value and value not in q.options
        ):
            raise RegistrationError("Please check your answers and try again.")
        rows.append(Answer(registration=reg, field_key=q.key, label=q.label, kind=q.kind, value=value))
    Answer.objects.bulk_create(rows)


def register(*, event, slot_key, name, email, submission_key, consent, phone="", notes="", now=None, answers=None,
             notice_version=None):
    """``notice_version`` is the version the visitor saw (web signups). It is checked
    again under the slot lock, which sheet edits also take, so the stored notice is
    always the one shown. Without it the current notice is recorded."""
    now = now or timezone.now()
    email = (email or "").strip().lower()
    if not consent:
        raise RegistrationError("Please agree to how we use your details.")
    try:
        slot_id = Slot.objects.only("id").get(event=event, key=slot_key, is_active=True).pk
    except (Slot.DoesNotExist, ValueError, ValidationError):
        raise RegistrationError("Please choose one of the listed options.")

    try:
        with transaction.atomic():
            slot = _lock_slot(slot_id)
            # Retried / double-clicked submission: same key returns the original result.
            existing = Registration.objects.filter(submission_key=submission_key).first()
            if existing:
                if existing.slot_id != slot.pk or existing.email != email:
                    raise RegistrationError("Please reload the form before making another booking.")
                return Result(existing, created=False, duplicate=True)
            same_person = slot.registrations.filter(email=email, status__in=Registration.ACTIVE).first()
            if same_person:
                return Result(same_person, created=False, duplicate=True)

            event = Event.objects.get(pk=slot.event_id)
            if not slot.is_active or not event.registration_open(now):
                raise RegistrationClosed("Registration for this event is closed.")
            notice = privacy.current_notice(event)
            if notice_version is not None and notice_version != notice.version:
                raise StaleNotice(privacy.STALE_MESSAGE)

            _fill_from_waitlist(slot, now)  # waitlisted people keep priority
            if held_count(slot) < slot.capacity:
                status = R.CONFIRMED
            elif slot.waitlist_enabled:
                status = R.WAITLISTED
            else:
                raise SlotFull("Sorry, this option has just filled up. Please choose another.")

            reg = Registration.objects.create(
                event=event,
                slot=slot,
                name=name.strip(),
                email=email,
                phone=(phone or "").strip(),
                notes=(notes or "").strip(),
                consent=True,
                consent_at=now,
                consent_wording=notice.consent_wording,
                notice_version=notice.version,
                notice_text=notice.text,
                status=status,
                submission_key=submission_key,
                created_at=now,
                confirmed_at=now if status == R.CONFIRMED else None,
            )
            _snapshot_answers(reg, answers)
            enqueue(K.CONFIRMATION if status == R.CONFIRMED else K.WAITLISTED, reg)
            return Result(reg, created=True)
    except IntegrityError:
        # A concurrent request with the same key/email won the race.
        reg = (
            Registration.objects.filter(submission_key=submission_key).first()
            or Registration.objects.filter(
                slot_id=slot_id, email=email, status__in=Registration.ACTIVE
            ).first()
        )
        if reg is None:
            raise
        if reg.slot_id != slot_id or reg.email != email:
            raise RegistrationError("Please reload the form before making another booking.") from None
        return Result(reg, created=False, duplicate=True)


# ---------------------------------------------------------------- cancel / offers


def cancel(registration, now=None):
    """Cancel and release the place. Returns True if something changed."""
    now = now or timezone.now()
    with transaction.atomic():
        slot = _lock_slot(registration.slot_id)
        reg = Registration.objects.select_for_update().get(pk=registration.pk)
        if not reg.is_active:
            return False
        was_holding = reg.status in Registration.HOLDING
        reg.status = R.CANCELED
        reg.canceled_at = now
        reg.save(update_fields=["status", "canceled_at", "updated_at"])
        enqueue(K.CANCELLATION, reg)
        if was_holding:
            _fill_from_waitlist(slot, now)
        registration.status, registration.canceled_at = reg.status, reg.canceled_at
        return True


def accept_offer(registration, now=None):
    """Confirm an offered place. Returns the final status."""
    now = now or timezone.now()
    with transaction.atomic():
        slot = _lock_slot(registration.slot_id)
        reg = Registration.objects.select_for_update().get(pk=registration.pk)
        if reg.status == R.OFFERED and reg.offer_expires_at and reg.offer_expires_at > now and slot.is_active and slot.event.is_published and not slot.event.is_canceled and slot.event.starts_at > now:
            reg.status = R.CONFIRMED
            reg.confirmed_at = now
            reg.save(update_fields=["status", "confirmed_at", "updated_at"])
            enqueue(K.CONFIRMATION, reg)
        elif reg.status == R.OFFERED:
            _fill_from_waitlist(slot, now)  # expires this offer and moves on
            reg.refresh_from_db()
        registration.status = reg.status
        return reg.status


# ---------------------------------------------------------------- event changes


def notify_event_update(event, changed_fields, previous_status=None):
    """Call after saving an event. Queues change/cancellation notices to active registrants."""
    changed = set(changed_fields)
    became_canceled = event.is_canceled and previous_status != Event.Status.CANCELED
    material = bool(changed & set(Event.MATERIAL_FIELDS))
    if not (became_canceled or (material and not event.is_canceled)):
        return 0
    with transaction.atomic():
        Event.objects.filter(pk=event.pk).update(change_version=event.change_version + 1)
        event.change_version += 1
        regs = list(event.registrations.filter(status__in=Registration.ACTIVE))
        kind = K.EVENT_CANCELED if became_canceled else K.EVENT_CHANGED
        for reg in regs:
            if kind == K.EVENT_CHANGED:
                # Older unsent change notices are superseded; content renders from current data.
                reg.notifications.filter(
                    kind=K.EVENT_CHANGED, status=Notification.Status.PENDING
                ).update(status=Notification.Status.SKIPPED, last_error="Superseded by a newer change")
            enqueue(kind, reg, dedup_key=f"{kind}:{reg.pk}:{event.change_version}")
        return len(regs)


def queue_reminders(now=None):
    now = now or timezone.now()
    horizon = now + timedelta(hours=conf.reminder_hours())
    regs = Registration.objects.filter(
        status=R.CONFIRMED,
        event__status=Event.Status.SCHEDULED,
        event__standalone=False,
        event__is_template=False,
        event__starts_at__gt=now,
        event__starts_at__lte=horizon,
    ).select_related("event")
    count = 0
    for reg in regs:
        key = f"reminder:{reg.pk}:{reg.event.starts_at.isoformat()}"
        with transaction.atomic():
            if not Notification.objects.filter(dedup_key=key).exists():
                enqueue(K.REMINDER, reg, dedup_key=key)
                count += 1
    return count
