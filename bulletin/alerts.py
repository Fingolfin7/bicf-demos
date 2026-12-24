"""Phone alerts: send one now, or later, or again and again.

A ScheduledAlert is only a plan. When its time comes run_due() turns it into an ordinary
Announcement, so it appears under Updates in the app and its delivery is recorded there.
run_due() is called by the scheduler tick and, while the site is awake, by bulletin.ticker.
"""
import logging
from datetime import date, datetime, timedelta

from django.db import transaction
from django.utils import timezone

from events.conf import local_tz

from . import mail, push
from .models import Announcement, ScheduledAlert

logger = logging.getLogger(__name__)
Repeat = ScheduledAlert.Repeat
# "Starts in an hour" is worse than nothing when it arrives in the evening.
TOO_LATE = timedelta(hours=3)


def can_send(user):
    return user.is_active and user.has_perm("bulletin.send_alerts")


# ---------------------------------------------------------------- times


def at(day, clock):
    return datetime.combine(day, clock, tzinfo=local_tz())


def event_day(alert):
    if alert.event_page:
        return alert.event_page.date  # follows the signup sheet
    return alert.event.local_starts_at.date() if alert.event else None


def nth_weekday(year, month, weekday, nth):
    """The nth (0-based) such weekday of a month, or None: not every month has five Fridays."""
    first = date(year, month, 1)
    day = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * nth)
    return day if day.month == month else None


def _days(first, repeat):
    """Every date of a repeating alert, forever, in order."""
    if repeat == Repeat.MONTHLY:
        nth, year, month = (first.day - 1) // 7, first.year, first.month
        while True:
            day = nth_weekday(year, month, first.weekday(), nth)
            if day:
                yield day
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    step = timedelta(days=7 if repeat == Repeat.WEEKLY else 14)
    while True:
        yield first
        first += step


def next_time(alert, after):
    """When this alert goes out next, strictly after ``after``, or None when it is finished."""
    if alert.days_before is not None:
        day = event_day(alert)
        when = at(day - timedelta(days=alert.days_before), alert.at_time) if day else None
        return when if when and when > after else None
    first = alert.first_at.astimezone(local_tz())
    if not alert.repeat:
        return first if first > after else None
    clock = first.time()  # the same clock time in summer and winter
    for day in _days(first.date(), alert.repeat):
        if alert.repeat_until and day > alert.repeat_until:
            return None
        if at(day, clock) > after:
            return at(day, clock)


def follow_events(now):
    """Reminders move with their event. One that already went out is armed again if the event moves later."""
    for alert in ScheduledAlert.objects.filter(days_before__isnull=False).select_related("event", "event_page"):
        day = event_day(alert)
        if day is None:
            continue
        when = at(day - timedelta(days=alert.days_before), alert.at_time)
        if when != alert.next_at and (alert.next_at or when > now):
            ScheduledAlert.objects.filter(pk=alert.pk, next_at=alert.next_at).update(next_at=when)


# ---------------------------------------------------------------- content


def problem(alert, now):
    """Why this alert should not go out, in words for the person who set it up."""
    event, page = alert.event, alert.event_page
    if (event and event.is_canceled) or (page and page.canceled):
        return "the event is canceled"
    if (event and (not event.is_published or event.is_template)) or (page and not page.live):
        return "the event isn’t published"
    if (event and event.effective_ends_at < now) or (page and page.date < timezone.localdate(now, local_tz())):
        return "the event is over"
    if alert.reading and not alert.reading.live:
        return "the article isn’t published"
    return ""


def event_line(alert, now):
    """“Tomorrow, 17:00 · Maják Center”, written when it is sent so it is never out of date."""
    day = event_day(alert)
    if day is None:
        return ""
    source = alert.event_page or alert.event
    clock = source.time if alert.event_page else source.time_label
    ahead = (day - timezone.localdate(now, local_tz())).days
    word = {0: "Today", 1: "Tomorrow"}.get(ahead, f"{day:%A} {day.day} {day:%B}")
    when = word if clock == "All day" else f"{word}, {clock}"
    return " · ".join(part for part in (when, source.location) if part)[:240]


def announce(alert, now=None):
    """Publish an alert to the app and, if chosen, to phones and email subscribers."""
    now = now or timezone.now()
    page = alert.event_page
    sheet = alert.event or (page.sheet if page and page.signup_open else None)
    notice = Announcement.objects.create(
        title=alert.title, message=alert.message or event_line(alert, now), reading=alert.reading,
        event=sheet, event_page=None if sheet else page,
        **({"delivery": "Sending…"} if alert.phone else {}), **({"email_delivery": "Sending…"} if alert.email else {}))
    if alert.phone:
        transaction.on_commit(lambda: push.executor.submit(push.broadcast, notice.pk))
    if alert.email:
        transaction.on_commit(lambda: mail.executor.submit(mail.broadcast, notice.pk))
    return notice


# ---------------------------------------------------------------- running


def _run(pk, now):
    with transaction.atomic():
        # The row lock and the new next_at together make sure two runs never send the same alert.
        alert = (ScheduledAlert.objects.select_for_update(of=("self",), skip_locked=True)
                 .select_related("event", "event_page", "reading").filter(pk=pk, paused=False, next_at__lte=now).first())
        if alert is None:
            return False
        planned = alert.next_at.astimezone(local_tz())
        reason = problem(alert, now)
        if not reason and now - planned > TOO_LATE:
            reason = "the site was asleep and it was more than 3 hours late"
        alert.next_at = next_time(alert, now) if alert.repeat else None
        if reason:
            alert.note = f"Not sent on {planned.day} {planned:%B at %H:%M}: {reason}."
        else:
            announce(alert, now)
            alert.last_sent_at, alert.note = now, ""
        alert.save()
        return not reason


def run_due(now=None):
    now = now or timezone.now()
    follow_events(now)
    sent = 0
    for pk in list(ScheduledAlert.objects.filter(paused=False, next_at__lte=now).values_list("pk", flat=True)):
        try:
            sent += _run(pk, now)
        except Exception:  # one broken alert must not hold up the others
            logger.exception("Scheduled alert %s failed", pk)
    return sent
