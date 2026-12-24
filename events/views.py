import csv
import io
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST, require_safe

from . import conf, ics, notifications, privacy, services, tokens
from .forms import RegistrationForm
from .models import Answer, Event, Notification, Registration

DOUBLE_TAP = timedelta(minutes=2)

R = Registration.Status


def _private(response):
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _public_event(slug):
    return get_object_or_404(Event, slug=slug, is_published=True, is_template=False)


def _calendar_url(event):
    """Standalone forms have a closing deadline, not a date to put in a calendar."""
    return None if event.standalone else ics.google_calendar_url(event)


def _questions(event):
    return list(event.questions.filter(is_active=True).order_by("position", "id"))


# ---------------------------------------------------------------- public


def _without_consent(data):
    """A changed notice must be agreed to again, so the old tick is dropped."""
    data = data.copy()
    data.pop("consent", None)
    return data


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def signup(request, slug):
    event = _public_event(slug)
    slots = services.availability(event)
    questions = _questions(event)
    notice = privacy.current_notice(event, questions)
    is_open = event.registration_open()
    error = None
    if request.method == "POST" and is_open:
        stale = not privacy.token_matches(request.POST.get(privacy.TOKEN_FIELD), event, notice)
        data = _without_consent(request.POST) if stale else request.POST
        form = RegistrationForm(data, slots=slots, questions=questions, consent_label=notice.consent_wording)
        if stale:
            error = privacy.STALE_MESSAGE
        elif form.is_valid():
            d = form.cleaned_data
            try:
                result = services.register(
                    event=event,
                    slot_key=d["slot"],
                    name=d["name"],
                    email=d["email"],
                    phone=d["phone"],
                    notes=d["notes"],
                    consent=d["consent"],
                    submission_key=d["submission_key"],
                    answers=form.answers(),
                    notice_version=notice.version,
                )
            except services.RegistrationError as exc:
                error = str(exc)
                event.refresh_from_db()
                slots = services.availability(event)
                questions = _questions(event)
                notice = privacy.current_notice(event, questions)
                data = _without_consent(request.POST) if isinstance(exc, services.StaleNotice) else request.POST
                form = RegistrationForm(data, slots=slots, questions=questions,
                                        consent_label=notice.consent_wording)
                is_open = event.registration_open()
            else:
                url = reverse("events:thanks", args=[event.slug])
                # A double tap sends the same random key twice within moments, before the first answer
                # has set the session. Later, the key alone no longer opens the receipt.
                tapped_twice = (result.registration.submission_key == d["submission_key"]
                                and timezone.now() - result.registration.created_at < DOUBLE_TAP)
                if result.created or tapped_twice:
                    # Only the original browser can manage the booking from its receipt.
                    public_id = str(result.registration.public_id)
                    owned = [b for b in request.session.get("own_bookings", []) if b != public_id]
                    request.session["own_bookings"] = (owned + [public_id])[-30:]
                elif str(result.registration.public_id) not in request.session.get("own_bookings", []):
                    return render(request, "events/duplicate.html", {"event": event})
                token = tokens.make(result.registration, tokens.THANKS)
                app = "&app=1" if request.GET.get("app") == "1" else ""
                return redirect(f"{url}?r={token}" + ("&dup=1" if result.registration.submission_key != d["submission_key"] else "") + app)
    else:
        form = RegistrationForm(slots=slots, questions=questions, consent_label=notice.consent_wording)
    status = 400 if (request.method == "POST" and (error or form.errors)) else 200
    return render(
        request,
        "events/signup.html",
        {"signup_base": "bulletin/base.html" if request.GET.get("app") == "1" else "base.html",
         "event": event, "slots": slots, "form": form, "is_open": is_open, "error": error,
         "google_calendar_url": _calendar_url(event), "notice": notice,
         "review_key": privacy.review_key(notice, questions) if not event.sensitive else "",
         "notice_token": privacy.make_token(event, notice), "notice_token_field": privacy.TOKEN_FIELD,
         "privacy_url": privacy.PRIVACY_URL, "live_email": conf.live_email()},
        status=status,
    )


@never_cache
@require_GET
def thanks(request, slug):
    event = _public_event(slug)
    public_id = tokens.read(request.GET.get("r", ""), tokens.THANKS, max_age=7 * 24 * 3600)
    reg = Registration.objects.filter(public_id=public_id, event=event).select_related("slot").first() if public_id else None
    if reg is None:
        raise Http404
    owns = str(reg.public_id) in request.session.get("own_bookings", [])
    reviewed = ""
    if owns and reg.consent and not event.sensitive and reg.is_active and request.GET.get("dup") != "1":
        questions = _questions(event)
        notice = privacy.current_notice(event, questions)
        if reg.notice_version == notice.version:
            reviewed = privacy.review_key(notice, questions)
    return _private(render(request, "events/thanks.html", {
        "signup_base": "bulletin/base.html" if request.GET.get("app") == "1" else "base.html",
        "reviewed": reviewed,
        "cancel_token": tokens.make(reg, tokens.CANCEL) if owns and reg.is_active else None,
        "offer_token": tokens.make(reg, tokens.OFFER) if owns and reg.status == R.OFFERED else None,
        "live_email": conf.delivers_to(reg.email),
        "event": event, "registration": reg, "duplicate": request.GET.get("dup") == "1",
        "google_calendar_url": _calendar_url(event), "privacy_url": privacy.PRIVACY_URL,
    }))


def _token_registration(token, purpose):
    public_id = tokens.read(token, purpose)
    reg = (
        Registration.objects.filter(public_id=public_id).select_related("event", "slot").first()
        if public_id else None
    )
    if reg is None:
        raise Http404
    return reg


@never_cache
@require_http_methods(["GET", "POST"])
def cancel(request, token):
    """GET only shows a confirmation, so link scanners never release a place."""
    reg = _token_registration(token, tokens.CANCEL)
    done = False
    if request.method == "POST" and reg.is_active:
        done = services.cancel(reg)
    return _private(render(request, "events/cancel.html", {
        "registration": reg, "event": reg.event, "done": done, "live_email": conf.delivers_to(reg.email),
    }))


@never_cache
@require_http_methods(["GET", "POST"])
def offer(request, token):
    reg = _token_registration(token, tokens.OFFER)
    accepted = False
    if request.method == "POST" and reg.status == R.OFFERED:
        accepted = services.accept_offer(reg) == R.CONFIRMED
    expired = reg.status == R.OFFERED and reg.offer_expires_at and reg.offer_expires_at <= timezone.now()
    return _private(render(request, "events/offer.html", {
        "registration": reg, "event": reg.event, "accepted": accepted, "expired": expired,
        "live_email": conf.delivers_to(reg.email),
        "cancel_token": tokens.make(reg, tokens.CANCEL),
        "offer_expires": reg.offer_expires_at.astimezone(conf.local_tz()) if reg.offer_expires_at else None,
    }))


@require_safe
def calendar(request, slug):
    event = _public_event(slug)
    if event.standalone:
        raise Http404
    response = HttpResponse(ics.build_ics(event), content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{event.slug}.ics"'
    return response


@never_cache
@require_safe
def availability(request, slug):
    """Public availability without any personal data."""
    event = _public_event(slug)
    return JsonResponse({
        "event": event.slug,
        "open": event.registration_open(),
        "canceled": event.is_canceled,
        "slots": [
            {k: s[k] for k in ("key", "label", "note", "capacity", "remaining", "full", "waitlist_enabled")}
            for s in services.availability(event)
        ],
    })


# ---------------------------------------------------------------- organizers

PERM = "events.view_attendees"


def organizer_only(view):
    return login_required(permission_required(PERM, raise_exception=True)(never_cache(view)))


def organizer_events_for(user):
    """Events this organizer may see. Templates are never listed. An event with
    assigned organizers is visible only to them (and superusers). An event without
    assignments stays visible to everyone holding the organizer permission, unless
    it is sensitive: sensitive sheets are never shared by default, so only assigned
    organizers and superusers see them (see ``privacy.can_view_attendees``)."""
    events = Event.objects.filter(is_template=False)
    if user.is_superuser:
        return events
    # Subqueries rather than joins, so per-event counts are never multiplied.
    assigned = Event.objects.filter(organizers__isnull=False).values("pk")
    mine = Event.objects.filter(organizers=user).values("pk")
    return events.filter((~Q(pk__in=assigned) & Q(sensitive=False)) | Q(pk__in=mine))


def _organizer_event(request, slug):
    event = get_object_or_404(organizer_events_for(request.user), slug=slug)
    if not privacy.can_view_attendees(request.user, event):  # second, per-sheet check
        raise Http404
    return event


@organizer_only
def organizer_events(request):
    visible = organizer_events_for(request.user)
    events = visible.annotate(
        confirmed=Count("registrations", filter=Q(registrations__status=R.CONFIRMED)),
        waiting=Count("registrations", filter=Q(registrations__status__in=[R.WAITLISTED, R.OFFERED])),
    )
    failed = Notification.objects.filter(status=Notification.Status.FAILED, event__in=visible.values("pk")).count()
    return _private(render(request, "events/organizer/event_list.html", {"events": events, "failed": failed}))


def _slot_totals(event):
    rows = []
    for slot in event.slots.annotate(
        confirmed=Count("registrations", filter=Q(registrations__status=R.CONFIRMED)),
        offered=Count("registrations", filter=Q(registrations__status=R.OFFERED)),
        waitlisted=Count("registrations", filter=Q(registrations__status=R.WAITLISTED)),
        canceled=Count("registrations", filter=Q(registrations__status__in=[R.CANCELED, R.EXPIRED])),
    ):
        slot.remaining = max(slot.capacity - slot.confirmed - slot.offered, 0)
        rows.append(slot)
    return rows


def _email_status(regs):
    latest = {}
    for n in Notification.objects.filter(registration__in=regs).order_by("created_at", "id"):
        latest[n.registration_id] = n
    failed = set(
        Notification.objects.filter(registration__in=regs, status=Notification.Status.FAILED)
        .values_list("registration_id", flat=True)
    )
    for reg in regs:
        n = latest.get(reg.pk)
        sent = n and n.status == Notification.Status.SENT
        reg.email_status = ("Simulated" if sent and not n.live else n.get_status_display()) if n else "—"
        reg.email_failed = reg.pk in failed
    return regs


def question_columns(event):
    """``[(key, header)]``: current questions by position, then removed questions that
    still have stored answers. Columns are identified by the question key, so renaming
    or reordering a question never mixes up answers."""
    columns = {str(q.key): q.label + ("" if q.is_active else " (hidden)")
               for q in event.questions.order_by("position", "id")}
    removed = {}
    for key, label in (Answer.objects.filter(registration__event=event)
                       .order_by("registration__created_at", "id").values_list("field_key", "label")):
        key = str(key)
        if key not in columns:
            removed[key] = f"{label} (removed)"  # latest snapshot label wins
    columns.update(removed)
    return list(columns.items())


def _attach_answers(regs, columns):
    for reg in regs:
        values = {str(a.field_key): a.value for a in reg.answers.all()}
        reg.answer_cells = [values.get(key, "") for key, _label in columns]
    return regs


def attendee_context(request, event):
    """Everything the attendee list shows. Callers check access to the event first."""
    regs = (event.registrations.select_related("slot").prefetch_related("answers")
            .order_by("slot__position", "slot_id", "created_at", "id"))
    status = request.GET.get("status")
    if status in R.values:
        regs = regs.filter(status=status)
    columns = question_columns(event)
    regs = _attach_answers(_email_status(list(regs)), columns)
    failed = Notification.objects.filter(event=event, status=Notification.Status.FAILED).select_related("registration")
    return {
        "event": event, "slots": _slot_totals(event), "registrations": regs,
        "statuses": R.choices, "status": status, "failed_notifications": failed,
        "question_headers": [label for _key, label in columns],
        "can_retry": request.user.has_perm("events.change_notification"),
    }


@organizer_only
def organizer_event(request, slug):
    event = _organizer_event(request, slug)
    return _private(render(request, "events/organizer/event_detail.html", attendee_context(request, event)))


@organizer_only
@require_POST
def organizer_retry(request, slug):
    """Send this event's failed emails again."""
    event = _organizer_event(request, slug)
    if not request.user.has_perm("events.change_notification"):
        raise PermissionDenied
    failed = Notification.objects.filter(event=event, status=Notification.Status.FAILED)
    ids = list(failed.values_list("pk", flat=True))
    notifications.retry(failed)
    result = notifications.process_outbox(ids=ids) if ids else {"sent": 0}
    messages.success(request, f"{result['sent']} of {len(ids)} emails sent. Any others will be tried again automatically.")
    back = request.POST.get("next", "")
    return redirect(back if back.startswith("/admin/events/signups/") else reverse("events:organizer_event", args=[event.slug]))


EXPORT_HEADERS = ["Slot", "Status", "Name", "Email", "Phone", "Notes", "Registered (Prague)",
                  "Canceled (Prague)", "Consent", "Email status", "Registration ID"]

_FORMULA_START = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


def _safe(value):
    """Prevent spreadsheet formula injection. Control characters that spreadsheets
    reject or ignore are removed first, so they cannot hide a leading formula sign."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    value = ILLEGAL_CHARACTERS_RE.sub("", "" if value is None else str(value))
    return "'" + value if value.lstrip().startswith(_FORMULA_START) or value.startswith(("\t", "\r", "\n")) else value


def _export_table(event):
    """Headers and rows (unescaped) including one column per custom question."""
    tz = conf.local_tz()
    fmt = lambda dt: dt.astimezone(tz).strftime("%Y-%m-%d %H:%M") if dt else ""
    columns = question_columns(event)
    regs = list(event.registrations.select_related("slot").prefetch_related("answers")
                .order_by("slot__position", "slot_id", "created_at", "id"))
    regs = _attach_answers(_email_status(regs), columns)
    rows = [
        [r.slot.label, r.get_status_display(), r.name, r.email, r.phone, r.notes,
         fmt(r.created_at), fmt(r.canceled_at), "yes" if r.consent else "no",
         r.email_status, str(r.public_id)] + r.answer_cells
        for r in regs
    ]
    return EXPORT_HEADERS + [label for _key, label in columns], rows


@organizer_only
def organizer_export(request, slug, fmt):
    event = _organizer_event(request, slug)
    if fmt not in ("csv", "xlsx"):
        raise Http404
    filename = f"{event.slug}-attendees-{timezone.localdate():%Y%m%d}"
    headers, rows = _export_table(event)
    if fmt == "csv":
        buf = io.StringIO()
        buf.write("﻿")  # Excel-friendly UTF-8
        writer = csv.writer(buf)
        writer.writerow([_safe(v) for v in headers])
        for row in rows:
            writer.writerow([_safe(v) for v in row])
        response = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
        return _private(response)

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendees"
    ws.append([_safe(v) for v in headers])
    for row in rows:
        ws.append([_safe(v) for v in row])
    buf = io.BytesIO()
    wb.save(buf)
    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return _private(response)
