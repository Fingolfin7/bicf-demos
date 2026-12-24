"""Superuser privacy request desk at /staff/privacy/.

Find what the site holds for one exact email address, export it for a verified person, and erase
selected categories after a second, signed confirmation.

* Every response needs an active superuser and is never cached. GET shows an empty search form;
  addresses only travel in POST bodies, never in query strings, filenames or logs. Nothing is emailed.
* Erasure covers event bookings (with their answers and email records), contact messages, prayer
  requests, email updates and untouched, inactive account requests. It refuses active bookings for events that
  haven't finished (cancel first) and bookings with emails still queued or sending. Sign-in accounts
  are exported but never changed.
* The confirmation proof is signed, expires, and is bound to the superuser, the address, the chosen
  categories and a digest of the exact rows reviewed. On erase the rows are locked and re-checked;
  any difference (new, changed or blocked rows) means nothing is erased.
* PrivacyLog stores only the action, the superuser and counts.
* Retention is handled elsewhere (/staff/retention/).
"""

import json

from django import forms
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.db import transaction
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from bulletin.models import EmailPreference
from church.models import ContactMessage, PrayerRequest
from events.models import Answer, Event, Notification, Registration, Slot

from .accounts import normalize_email, request_problem
from .models import PendingRequest, PrivacyLog

SALT = "staging.privacy.erase"
PROOF_AGE = 10 * 60  # seconds a reviewed erasure stays valid
TEMPLATE = "admin/privacy_desk.html"
IN_FLIGHT = (Notification.Status.PENDING, Notification.Status.SENDING)

CATEGORIES = {
    "registrations": "Event bookings, with their answers and email records",
    "contact_messages": "Contact form messages",
    "prayer_requests": "Prayer requests",
    "email_updates": "Email updates they asked for",
    "account_requests": "Account requests still waiting for approval",
}
COUNT_LABELS = {
    "registrations": "event bookings",
    "answers": "answers to booking questions",
    "notifications": "booking email records",
    "contact_messages": "contact messages",
    "prayer_requests": "prayer requests",
    "email_updates": "email update subscriptions",
    "account_requests": "account requests (with their unused accounts)",
    "accounts": "sign-in accounts (exported only, never erased)",
}
LIVE_BOOKING = ("Active booking for an event that hasn't finished. Cancel it first (the person's cancel link "
                "or the organizer tools), then search again.")
EMAIL_IN_FLIGHT = "An email about this booking is still queued or being sent. Wait until it has gone, then search again."


class EmailForm(forms.Form):
    email = forms.EmailField(max_length=254)


def _posted_email(request):
    form = EmailForm(request.POST)
    return normalize_email(form.cleaned_data["email"]) if form.is_valid() else None


def _email_digest(email):
    return salted_hmac("staging.privacy.email", email).hexdigest()


# ---------------------------------------------------------------- finding records

def _registration_block(reg, now):
    end = reg.event.closes_at if reg.event.standalone else reg.event.effective_ends_at
    if reg.is_active and not reg.event.is_canceled and end > now:
        return LIVE_BOOKING
    if any(n.status in IN_FLIGHT for n in reg.notification_list):
        return EMAIL_IN_FLIGHT
    return ""


def collect(email, lock=False):
    """Every row held for this exact address (case-insensitive, never partial), with any reason it must stay.

    With ``lock`` the rows are locked for update; call inside a transaction.
    """
    now = timezone.now()

    def rows(model, **filters):
        qs = model._default_manager.filter(**filters).order_by("pk")
        return list(qs.select_for_update() if lock else qs)

    regs = rows(Registration, email__iexact=email)
    ids = [r.pk for r in regs]
    events = Event.objects.in_bulk({r.event_id for r in regs})
    slots = Slot.objects.in_bulk({r.slot_id for r in regs})
    answers, notifications = {}, {}
    for a in rows(Answer, registration_id__in=ids):
        answers.setdefault(a.registration_id, []).append(a)
    for n in rows(Notification, registration_id__in=ids):
        notifications.setdefault(n.registration_id, []).append(n)
    for r in regs:
        r.event, r.slot = events[r.event_id], slots[r.slot_id]
        r.answer_list, r.notification_list = answers.get(r.pk, []), notifications.get(r.pk, [])
        r.blocked = _registration_block(r, now)

    # Match the saved address, not a username that happens to look like one.
    # Use the same lock order as account approval (request before account).
    user_ids = get_user_model()._default_manager.filter(email__iexact=email).values("pk")
    pending = rows(PendingRequest, user_id__in=user_ids)
    users = rows(get_user_model(), email__iexact=email)
    by_id = {u.pk: u for u in users}
    pending = [p for p in pending if p.user_id in by_id]
    for p in pending:
        p.user = by_id[p.user_id]
        problem = request_problem(p, p.user)
        p.blocked = f"{problem} The account is kept. Handle it in Account requests." if problem else ""

    found = {"registrations": regs, "contact_messages": rows(ContactMessage, email__iexact=email),
             "prayer_requests": rows(PrayerRequest, email__iexact=email),
             "email_updates": rows(EmailPreference, email__iexact=email), "account_requests": pending}
    for key in ("contact_messages", "prayer_requests", "email_updates"):
        for row in found[key]:
            row.blocked = ""
    found["accounts"] = users
    return found


def erasable(found, categories):
    return {c: [row for row in found[c] if not row.blocked] for c in categories}


def scope_digest(plan):
    """Fingerprint of the exact rows (and dependent rows) an erasure would remove."""
    def values(obj):
        return [getattr(obj, f.attname) for f in obj._meta.concrete_fields]

    def key(category, row):
        if category == "registrations":
            return [values(row), [values(a) for a in row.answer_list], [values(n) for n in row.notification_list]]
        if category == "account_requests":
            return [values(row), row.user.email, row.user.username, row.user.date_joined]
        return values(row)
    shape = {c: [key(c, row) for row in rows] for c, rows in plan.items()}
    return salted_hmac("privacy.selection", json.dumps(shape, sort_keys=True, default=str), algorithm="sha256").hexdigest()


def tally(found, categories):
    counts = {c: len(found[c]) for c in categories}
    if "registrations" in categories:
        counts["answers"] = sum(len(r.answer_list) for r in found["registrations"])
        counts["notifications"] = sum(len(r.notification_list) for r in found["registrations"])
    return counts


def labelled(counts):
    return [(COUNT_LABELS[k], n) for k, n in counts.items()]


def summary(found):
    names = {(r.name or "").strip().casefold()
             for key in ("registrations", "contact_messages", "prayer_requests") for r in found[key]} - {""}
    sections = [{"key": key, "label": label, "rows": found[key],
                 "erasable": sum(1 for r in found[key] if not r.blocked)} for key, label in CATEGORIES.items()]
    return {"step": "found", "sections": sections, "accounts": found["accounts"], "found": found,
            "name_count": len(names), "nothing": not any(found.values())}


# ---------------------------------------------------------------- export

def _when(value):
    return value.isoformat() if value else None


def export_data(email, found):
    """A readable copy for the person. Leaves out internal ids, tokens, delivery details and passwords."""
    pending_users = {p.user_id for p in found["account_requests"]}
    return {
        "about": {
            "email_address": email,
            "exported_at": _when(timezone.now()),
            "note": "Records the church website holds for this exact email address. Copies kept outside the "
                    "website, such as downloaded lists or emails, are not included.",
        },
        "event_bookings": [{
            "event": r.event.title, "event_starts": _when(r.event.starts_at), "option": r.slot.label,
            "status": r.get_status_display(), "name": r.name, "email": r.email, "phone": r.phone, "notes": r.notes,
            "booked_at": _when(r.created_at), "confirmed_at": _when(r.confirmed_at),
            "canceled_at": _when(r.canceled_at), "agreed_to_privacy_notice": r.consent,
            "agreed_at": _when(r.consent_at), "consent_wording": r.consent_wording,
            "privacy_notice_version": r.notice_version, "privacy_notice_text": r.notice_text,
            "answers": [{"question": a.label, "answer": a.value} for a in r.answer_list],
            "emails": [{"type": n.get_kind_display(), "status": n.get_status_display(),
                        "created_at": _when(n.created_at), "sent_at": _when(n.sent_at)} for n in r.notification_list],
        } for r in found["registrations"]],
        "contact_messages": [{"sent_at": _when(m.created_at), "name": m.name, "email": m.email, "topic": m.topic,
                              "message": m.message} for m in found["contact_messages"]],
        "prayer_requests": [{"sent_at": _when(p.created_at), "name": p.name, "email": p.email, "request": p.request}
                            for p in found["prayer_requests"]],
        "email_updates": [{"email": e.email, "church_news": e.news, "events": e.events, "newsletters": e.newsletters,
                           "last_changed": _when(e.updated)} for e in found["email_updates"]],
        "accounts": [{
            "username": u.get_username(), "email": u.email, "first_name": getattr(u, "first_name", ""),
            "last_name": getattr(u, "last_name", ""), "active": u.is_active, "staff": u.is_staff,
            "superuser": u.is_superuser, "joined": _when(getattr(u, "date_joined", None)),
            "last_sign_in": _when(u.last_login), "groups": sorted(u.groups.values_list("name", flat=True)),
            "waiting_for_approval": u.pk in pending_users,
        } for u in found["accounts"]],
    }


def _export(request, email):
    found = collect(email)
    body = json.dumps(export_data(email, found), indent=2, ensure_ascii=False)
    PrivacyLog.objects.create(action="export", actor_id=request.user.pk, counts=tally(found, [*CATEGORIES, "accounts"]))
    response = HttpResponse(body, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="privacy-export.json"'
    return response


# ---------------------------------------------------------------- erase

def _delete(plan):
    regs = plan.get("registrations", [])
    Answer.objects.filter(pk__in=[a.pk for r in regs for a in r.answer_list]).delete()
    Notification.objects.filter(pk__in=[n.pk for r in regs for n in r.notification_list]).delete()
    Registration.objects.filter(pk__in=[r.pk for r in regs]).delete()
    ContactMessage.objects.filter(pk__in=[m.pk for m in plan.get("contact_messages", [])]).delete()
    PrayerRequest.objects.filter(pk__in=[p.pk for p in plan.get("prayer_requests", [])]).delete()
    EmailPreference.objects.filter(pk__in=[e.pk for e in plan.get("email_updates", [])]).delete()
    # Deleting the unused, never-signed-in account removes its request too. Guarded again here.
    get_user_model()._default_manager.filter(
        pk__in=[p.user_id for p in plan.get("account_requests", [])], is_active=False, is_staff=False,
        is_superuser=False, last_login__isnull=True).delete()


def _review(request, email, categories):
    found = collect(email)
    plan = erasable(found, categories)
    proof = signing.dumps({"u": request.user.pk, "e": _email_digest(email), "c": categories,
                           "d": scope_digest(plan)}, salt=SALT)
    kept = [(CATEGORIES[c], r) for c in categories for r in found[c] if r.blocked]
    counts = tally(plan, categories)
    return {"step": "review", "email": email, "categories": categories, "proof": proof, "counts": counts,
            "count_rows": labelled(counts), "kept": kept, "anything": any(plan.values()),
            "minutes": PROOF_AGE // 60}


def _erase(request, email, categories):
    restart = "Search again and review before erasing. Nothing was erased."
    try:
        proof = signing.loads(request.POST.get("proof", ""), salt=SALT, max_age=PROOF_AGE)
    except signing.BadSignature:  # includes expiry
        return {"error": "This confirmation has expired or isn't valid. " + restart}
    if not isinstance(proof, dict) or proof.get("u") != request.user.pk or proof.get("e") != _email_digest(email) \
            or proof.get("c") != categories:
        return {"error": "This confirmation doesn't match this request. " + restart}
    if request.POST.get("final_confirm") != "yes":
        return {"error": "Tick the final confirmation box to erase. " + restart}
    with transaction.atomic():
        plan = erasable(collect(email, lock=True), categories)
        if scope_digest(plan) != proof.get("d"):
            return {"error": "The records changed since you reviewed them (something was added, changed or "
                             "erased). " + restart}
        counts = tally(plan, categories)
        _delete(plan)
        PrivacyLog.objects.create(action="erase", actor_id=request.user.pk, counts=counts)
    return {"step": "done", "count_rows": labelled(counts)}


# ---------------------------------------------------------------- view

def _post(request):
    email = _posted_email(request)
    if email is None:
        return {"error": "Enter one full email address, for example name@example.com."}
    step = request.POST.get("step")
    if step == "search":
        return {"email": email, **summary(collect(email))}
    if step not in {"export", "review", "erase"}:
        return {"error": "Unknown action. Nothing was changed."}
    if request.POST.get("identity_checked") != "yes":
        return {"email": email, **summary(collect(email)),
                "error": "Confirm you have verified the person's identity. Nothing was exported or erased."}
    if step == "export":
        return _export(request, email)
    categories = [c for c in CATEGORIES if c in request.POST.getlist("category")]
    if not categories:
        return {"email": email, **summary(collect(email)), "error": "Choose at least one category to erase."}
    if step == "review":
        return _review(request, email, categories)
    result = _erase(request, email, categories)
    if "error" in result:
        result.update(email=email, **summary(collect(email)))
    return result


@sensitive_post_parameters()
@csrf_protect
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def desk(request):
    user = request.user
    if not user.is_authenticated:
        return redirect_to_login(request.path, login_url="/review/")
    if not (user.is_active and user.is_superuser):
        return HttpResponseForbidden("Only superusers can use the privacy desk.")
    context = _post(request) if request.method == "POST" else {}
    if isinstance(context, HttpResponse):
        return context
    context = {**admin.site.each_context(request), "title": "Privacy requests",
               "category_choices": CATEGORIES.items(), **context}
    return render(request, TEMPLATE, context)
