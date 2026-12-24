"""Alerts screen in the website editor (/admin/alerts/): send now, schedule, repeat, pause."""
import hashlib
import secrets
from datetime import time as clock, timedelta
from functools import wraps
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from church import queries
from church.models import EventPage
from events.conf import local_tz
from events.models import Event
from staging.models import Scheduler

from . import alerts, ticker
from .models import Announcement, Device, EmailPreference, ScheduledAlert
from .views import public_sheets, publications

DAYS_BEFORE = [("0", "On the day"), ("1", "The day before"), ("2", "2 days before"), ("3", "3 days before"),
               ("7", "A week before")]
OVERDUE = timedelta(minutes=100)


def sender_view(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not alerts.can_send(request.user):
            raise PermissionDenied
        with timezone.override(local_tz()):
            return view(request, *args, **kwargs)
    return never_cache(wrapped)


# ---------------------------------------------------------------- what an alert can point to


def link_choices():
    """Upcoming events first, then the newest articles and newsletters."""
    events, attached = [], set()
    for page in queries.upcoming_events():
        attached.add(page.signup_slug)
        if not page.canceled:
            events.append((page.date, f"page:{page.pk}", page.title))
    for sheet in public_sheets().filter(starts_at__gte=timezone.now()):
        if sheet.slug not in attached:
            events.append((sheet.local_starts_at.date(), f"sheet:{sheet.pk}", sheet.title))
    reading = publications().order_by("-first_published_at")[:15]
    return [("", "Nothing, just the message"),
            ("Events", [(key, f"{title} ({day:%a} {day.day} {day:%b})") for day, key, title in sorted(events)]),
            ("Articles and newsletters", [(f"read:{post.pk}", post.title) for post in reading])]


def link_of(alert):
    if alert.event_page_id:
        return f"page:{alert.event_page_id}"
    if alert.event_id:
        return f"sheet:{alert.event_id}"
    return f"read:{alert.reading_id}" if alert.reading_id else ""


def link_target(value):
    """{"event_page"/"event"/"reading": object} for a choice, or None when it no longer exists."""
    fields = dict.fromkeys(("event_page", "event", "reading"))
    if not value:
        return fields
    kind, _, pk = value.partition(":")
    found = {"page": (EventPage.objects.all(), "event_page"), "sheet": (Event.objects.filter(is_template=False), "event"),
             "read": (publications(), "reading")}.get(kind)
    target = found[0].filter(pk=pk).first() if found and pk.isdecimal() and len(pk) < 19 else None
    return {**fields, found[1]: target} if target else None


# ---------------------------------------------------------------- form


class AlertForm(forms.Form):
    title = forms.CharField(max_length=80, label="Title", widget=forms.TextInput(attrs={"autocomplete": "off"}),
                            help_text="The bold line on the phone. Keep it short.")
    message = forms.CharField(max_length=240, required=False, widget=forms.Textarea(attrs={"rows": 3}), label="Message",
                              help_text="For an event you can leave this empty. We then write the day, time and place for you.")
    link = forms.ChoiceField(required=False, label="Link to")
    when = forms.ChoiceField(widget=forms.RadioSelect, label="When should it go out?", initial="now")
    date = forms.DateField(required=False, label="Date", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    time = forms.TimeField(required=False, label="Time (Brno)", widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"))
    repeat = forms.ChoiceField(required=False, choices=ScheduledAlert.Repeat.choices, label="Repeat")
    repeat_until = forms.DateField(required=False, label="Stop repeating after",
                                   widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                                   help_text="Leave empty to keep going until you stop it.")
    days_before = forms.ChoiceField(required=False, choices=DAYS_BEFORE, initial="1", label="Day")
    before_time = forms.TimeField(required=False, label="Time (Brno)", initial=clock(18),
                                  widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"))
    phone = forms.BooleanField(required=False, initial=True)
    email = forms.BooleanField(required=False)

    WHEN = [("now", "Right now"), ("at", "At a date and time I choose"), ("before", "Before the event, even if the event moves")]

    def __init__(self, *args, alert=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.alert = alert
        self.fields["when"].choices = self.WHEN[1:] if alert else self.WHEN
        choices, current = link_choices(), link_of(alert) if alert else ""
        known = {key for label, group in choices[1:] for key, _ in group}
        if current and current not in known:
            choices.append((current, str(alert.event_page or alert.event or alert.reading)))
        self.fields["link"].choices = choices
        phones = Device.objects.count()
        self.fields["phone"].label = f"Show it on phones ({phones} {'phone has' if phones == 1 else 'phones have'} alerts on)"
        self.fields["phone"].help_text = "It may show on a locked screen, so never include anything private. " \
                                         "It always appears under Updates in the app."
        people = EmailPreference.objects.count()
        self.fields["email"].label = f"Also email it ({people} {'person gets' if people == 1 else 'people get'} email updates)"
        self.fields["email"].help_text = "Events, newsletters and other news each go only to the people who ticked that kind."

    def clean(self):
        data = super().clean()
        when = data.get("when")
        self.target = link_target(data.get("link"))
        if self.target is None:
            self.add_error("link", "This is no longer available. Choose something else.")
            return data
        is_event = self.target["event"] or self.target["event_page"]
        if not data.get("message") and not is_event and "message" not in self.errors:
            self.add_error("message", "Write a message, or link to an event.")
        if when == "at":
            for name in ("date", "time"):
                if not data.get(name) and name not in self.errors:
                    self.add_error(name, f"Choose a {name}.")
            if data.get("date") and data.get("time"):
                if not data.get("repeat") and alerts.at(data["date"], data["time"]) <= timezone.now():
                    self.add_error("date", "This time has already passed.")
                if data.get("repeat") and data.get("repeat_until") and data["repeat_until"] < data["date"]:
                    self.add_error("repeat_until", "This is before the first alert.")
        elif when == "before":
            if not is_event:
                self.add_error("link", "Choose the event this reminder is for.")
            elif not data.get("before_time"):
                self.add_error("before_time", "Choose a time.")
        if not self.errors and when != "now":
            plan = self.build(self.alert or ScheduledAlert())
            if plan.next_at is None:
                self.add_error("repeat_until" if when == "at" else "days_before", "That time has already passed.")
        if not self.errors:
            reason = alerts.problem(ScheduledAlert(**self.target), timezone.now())
            if reason:
                self.add_error("link", f"This can’t be sent because {reason}.")
        return data

    def build(self, alert):
        data, before = self.cleaned_data, self.cleaned_data["when"] == "before"
        for name, value in self.target.items():
            setattr(alert, name, value)
        alert.title, alert.message = data["title"], data.get("message", "")
        alert.phone, alert.email = data["phone"], data["email"]
        alert.days_before = int(data["days_before"] or 0) if before else None
        alert.at_time = data["before_time"] if before else None
        alert.first_at = alerts.at(data["date"], data["time"]) if data["when"] == "at" else None
        alert.repeat = data.get("repeat", "") if data["when"] == "at" else ""
        alert.repeat_until = data.get("repeat_until") if alert.repeat else None
        alert.next_at = None if data["when"] == "now" else alerts.next_time(alert, timezone.now())
        return alert


def initial_for(alert):
    first = alert.first_at.astimezone(local_tz()) if alert.first_at else None
    return {"title": alert.title, "message": alert.message, "link": link_of(alert), "phone": alert.phone,
            "email": alert.email, "when": "at" if first else "before", "date": first and first.date(),
            "time": first and first.time(), "repeat": alert.repeat, "repeat_until": alert.repeat_until,
            "days_before": str(1 if alert.days_before is None else alert.days_before),
            "before_time": alert.at_time or clock(18)}


def new_alert_url(**initial):
    return reverse("alerts_add") + "?" + urlencode({k: v for k, v in initial.items() if v})


# ---------------------------------------------------------------- screens


def timing(alert):
    """How a plan reads in the list, e.g. “Every week, Friday at 18:00”."""
    if alert.days_before is not None:
        return f"{dict(DAYS_BEFORE).get(str(alert.days_before), f'{alert.days_before} days before')} at {alert.at_time:%H:%M}"
    first = alert.first_at.astimezone(local_tz())
    if not alert.repeat:
        return "Once"
    if alert.repeat == ScheduledAlert.Repeat.MONTHLY:
        nth = ("first", "second", "third", "fourth", "fifth")[(first.day - 1) // 7]
        text = f"Every {nth} {first:%A} of the month at {first:%H:%M}"
    else:
        text = f"{alert.get_repeat_display()}, {first:%A} at {first:%H:%M}"
    return text + (f", until {alert.repeat_until.day} {alert.repeat_until:%B %Y}" if alert.repeat_until else "")


def wake_up_state():
    """The free host sleeps, so alerts are only on time if something wakes the site every hour."""
    last = Scheduler.objects.aggregate(last=Max("last_run"))["last"]
    return {"last_wake": last, "wake_overdue": settings.STAGING and not settings.ALWAYS_ON and (last is None or timezone.now() - last > OVERDUE)}


@sender_view
@require_safe
def index(request):
    alerts.follow_events(timezone.now())
    plans = list(ScheduledAlert.objects.select_related("event", "event_page", "reading"))
    for plan in plans:
        plan.timing, plan.target = timing(plan), plan.event_page or plan.event or plan.reading
        plan.problem = alerts.problem(plan, timezone.now()) if plan.next_at else ""
    return render(request, "bulletin/desk/index.html", {
        "plans": [p for p in plans if p.next_at], "missed": [p for p in plans if not p.next_at and p.note],
        "sent": Announcement.objects.all()[:20], **wake_up_state()})


@sender_view
@require_http_methods(["GET", "HEAD", "POST"])
def edit(request, pk=None):
    alert = get_object_or_404(ScheduledAlert, pk=pk) if pk else None
    if request.method == "POST":
        form = AlertForm(request.POST, alert=alert)
        if form.is_valid():
            with transaction.atomic():
                if alert:  # never overwrite a run that is happening at this moment
                    alert = ScheduledAlert.objects.select_for_update().get(pk=alert.pk)
                plan = form.build(alert or ScheduledAlert(created_by=request.user))
                if form.cleaned_data["when"] == "now":
                    alerts.announce(plan)
                    done = f"“{plan.title}” is on its way. Refresh this page in a moment to see how many phones got it."
                else:
                    plan.paused, plan.note = False, ""
                    plan.save()
                    when = plan.next_at.astimezone(local_tz())
                    done = f"“{plan.title}” is scheduled for {when:%A} {when.day} {when:%B at %H:%M}."
                    transaction.on_commit(ticker.nudge)
            messages.success(request, done)
            return redirect("alerts_index")
    elif alert:
        form = AlertForm(initial=initial_for(alert), alert=alert)
    else:
        given = {k: request.GET[k] for k in ("title", "message", "link", "when") if k in request.GET}
        form = AlertForm(initial={"when": "now", "phone": True, "days_before": "1", "before_time": clock(18), **given})
    return render(request, "bulletin/desk/edit.html", {"form": form, "alert": alert, **wake_up_state()},
                  status=400 if form.errors else 200)


@sender_view
@require_POST
def change(request, pk):
    """Pause, resume or delete one plan."""
    with transaction.atomic():
        alert = ScheduledAlert.objects.select_for_update().filter(pk=pk).first()
        action = request.POST.get("action")
        if alert is None:
            messages.info(request, "That alert was already deleted.")
        elif action == "delete":
            alert.delete()
            messages.success(request, f"Deleted “{alert.title}”. It won’t be sent.")
        elif action == "pause":
            alert.paused = True
            alert.save()
            messages.success(request, f"Paused “{alert.title}”. Nothing goes out until you resume it.")
        elif action == "resume":
            alert.next_at = alerts.next_time(alert, timezone.now())
            if alert.next_at:
                alert.paused = False
                alert.save()
                messages.success(request, f"Resumed “{alert.title}”.")
            else:
                messages.error(request, f"The time for “{alert.title}” passed while it was paused. Edit it and choose a new time.")
        transaction.on_commit(ticker.nudge)
    return redirect("alerts_index")


@sender_view
@require_POST
def withdraw(request, pk):
    """Take a sent alert out of the app. It cannot be pulled back from phones."""
    notice = Announcement.objects.filter(pk=pk).first()
    if notice:
        notice.delete()
        messages.success(request, f"Removed “{notice.title}” from the app. Phones that already showed it keep it.")
    return redirect("alerts_index")


@sender_view
@require_http_methods(["GET", "HEAD", "POST"])
def timer(request):
    """Superusers connect an outside timer. The key is shown once and only its fingerprint is stored."""
    if not request.user.is_superuser:
        raise PermissionDenied
    key = None
    if request.method == "POST":
        key = secrets.token_urlsafe(40)
        Scheduler.objects.create(digest=hashlib.sha256(key.encode()).hexdigest())
    return render(request, "bulletin/desk/timer.html", {
        "key": key, "address": settings.SITE_URL + reverse("tick"), "timers": Scheduler.objects.order_by("pk"),
        **wake_up_state()})


urlpatterns = [
    path("", index, name="alerts_index"),
    path("add/", edit, name="alerts_add"),
    path("<int:pk>/", edit, name="alerts_edit"),
    path("<int:pk>/change/", change, name="alerts_change"),
    path("sent/<int:pk>/remove/", withdraw, name="alerts_withdraw"),
    path("timer/", timer, name="alerts_timer"),
]
