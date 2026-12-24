"""Events screen in the website editor (/admin/events/).

One form makes the public event page and, when people need to sign up, its signup sheet.
The sheet stays the source of truth for date, time and place (see EventPage.follow_sheet).
The full page editor and signup sheet builder remain available for anything unusual.
"""
import re
from datetime import time, timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.forms.models import inlineformset_factory
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from wagtail.admin.messages import button, success
from wagtail.admin.rich_text import get_rich_text_editor_widget
from wagtail.images import get_image_model
from wagtail.images.widgets import AdminImageChooser
from wagtail.rich_text import RichText

from bulletin import alerts, ticker
from bulletin.desk import new_alert_url
from bulletin.models import ScheduledAlert
from events import builder, services
from events.conf import local_tz
from events.models import Event, Registration, Slot
from events.views import attendee_context, organizer_events_for

from .models import EventPage, WeekPage
from .queries import prague_today

REMINDER_TIME = time(18)
TEXT_FEATURES = ["bold", "italic", "h3", "ol", "ul", "link"]
CLOCK = re.compile(r"(\d{1,2}:\d{2})(?:\s*[–-]\s*(\d{1,2}:\d{2}))?")


def can_use(user):
    return builder.can_build(user)


def desk_view(view):
    return builder.builder_view(view)  # same access rule, Prague time and no caching


# ---------------------------------------------------------------- form


def _date(**kwargs):
    return forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), **kwargs)


def _time(**kwargs):
    return forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"), **kwargs)


class EventDeskForm(forms.Form):
    title = forms.CharField(max_length=200, label="What is it called?", widget=forms.TextInput(attrs={"autocomplete": "off"}))
    date = _date(label="Date")
    start = _time(label="Starts", required=False, help_text="Leave empty for an all-day event.")
    end = _time(label="Ends", required=False)
    location = forms.CharField(max_length=160, label="Where", initial="Maják Center")
    summary = forms.CharField(max_length=400, label="In a sentence or two", widget=forms.Textarea(attrs={"rows": 2}),
                              help_text="Shown in lists and in the app.")
    details = forms.CharField(required=False, label="More details",
                              widget=get_rich_text_editor_widget(features=TEXT_FEATURES))
    image = forms.ModelChoiceField(queryset=None, required=False, label="Photo", widget=AdminImageChooser)
    signup = forms.BooleanField(required=False, label="People need to sign up")
    closes = _date(label="Last day to sign up", required=False, help_text="Leave empty to keep signups open until the event starts.")
    remind = forms.BooleanField(required=False, label="Remind everyone who has the app, at 18:00 the day before")
    end_date = _date(label="Last day", required=False, help_text="Only for events that last more than one day.")
    time_note = forms.CharField(max_length=80, required=False, label="Say the time in words instead",
                                help_text="For example “after the service”. Shown in place of the clock time.")
    is_sample = forms.BooleanField(required=False, label="This is only a test event",
                                   help_text="It gets a clear “sample” label on the website.")
    version = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, page=None, sheet=None, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.page, self.sheet = page, sheet
        self.fields["image"].queryset = get_image_model().objects.all()
        if page and not simple_body(page):
            del self.fields["details"]
        if not alerts.can_send(user):
            del self.fields["remind"]

    def moments(self):
        """Start and end as real times, for the signup sheet."""
        data = self.cleaned_data
        start, last = alerts.at(data["date"], data["start"] or time(0)), data.get("end_date") or data["date"]
        if data.get("end"):
            return start, alerts.at(last, data["end"])
        return start, alerts.at(last, time(23, 59)) if last != data["date"] else None

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        if data.get("end") and not data.get("start"):
            self.add_error("start", "Add a start time as well.")
            return data
        if data.get("end_date") == data["date"]:
            data["end_date"] = None
        if data.get("end_date") and data["end_date"] < data["date"]:
            self.add_error("end_date", "The last day is before the first day.")
            return data
        start, end = self.moments()
        if end and end <= start:
            self.add_error("end", "The end must be after the start.")
        # An old event can still be corrected, but a new date in the past is a slip.
        if data["date"] < prague_today() and "date" in self.changed_data:
            self.add_error("date", "This date has already passed.")
        if data.get("closes") and data["closes"] > data["date"]:
            self.add_error("closes", "Signups must close by the day of the event.")
        return data


class ChoiceForm(forms.ModelForm):
    class Meta:
        model = Slot
        fields = ["label", "capacity"]
        labels = {"label": "What people sign up for", "capacity": "Places"}
        widgets = {"label": forms.TextInput(attrs={"placeholder": "e.g. I’m coming, or Bring a dessert", "autocomplete": "off"}),
                   "capacity": forms.NumberInput(attrs={"min": 1, "inputmode": "numeric"})}


class ChoiceFormSet(builder.SheetFormSet):
    def clean(self):
        super().clean()
        if not any(self.errors) and not self.kept_forms():
            raise forms.ValidationError("Add at least one thing people can sign up for.")


Choices = inlineformset_factory(Event, Slot, form=ChoiceForm, formset=ChoiceFormSet, extra=0, can_delete=True,
                                max_num=50, validate_max=True, absolute_max=100)


def bind_choices(sheet, data=None):
    choices = Choices(data, instance=sheet or Event(), prefix="choices",
                      queryset=Slot.objects.filter(is_active=True).order_by("position", "pk"))
    if data is None and not (sheet and sheet.pk):
        choices.extra, choices.initial_extra = 1, [{"label": "I’m coming", "capacity": 30}]
    return choices


def simple_body(page):
    """The details box can edit plain text. Photos and other sections belong to the page editor."""
    return len(page.body) == 0 or (len(page.body) == 1 and page.body[0].block_type == "paragraph")


def reminder_for(page):
    return ScheduledAlert.objects.filter(event_page=page, days_before=1, at_time=REMINDER_TIME).first() if page else None


def initial_for(page, sheet):
    data = {"title": page.title, "date": page.date, "location": page.location, "summary": page.summary,
            "image": page.image, "signup": bool(sheet), "is_sample": page.is_sample, "remind": bool(reminder_for(page))}
    if simple_body(page) and len(page.body):
        data["details"] = page.body[0].value.source
    if sheet:
        start, end = sheet.local_starts_at, sheet.local_ends_at
        data.update(time_note=sheet.time_note, start=None if sheet.all_day else start.time(),
                    end=end.time() if end and not sheet.all_day else None,
                    end_date=end.date() if end and end.date() != start.date() else None,
                    closes=sheet.registration_closes_at and sheet.registration_closes_at.astimezone(local_tz()).date())
    elif match := CLOCK.fullmatch(page.time.strip()):
        data.update(start=match[1], end=match[2])
    elif page.time != "All day":
        data["time_note"] = page.time
    return data


def version_of(page, sheet):
    """Changes whenever somebody saves the page or the sheet."""
    return f"{page.latest_revision_id}:{sheet.updated_at.timestamp() if sheet else 0}"


# ---------------------------------------------------------------- saving


def write_sheet(sheet, data, form, choices, publish):
    """Create or update the signup sheet. Returns (sheet, how many people were told of a change)."""
    new = sheet is None
    sheet = sheet or Event(slug=builder.free_slug(data["title"]), is_published=False)
    before = {name: getattr(sheet, name) for name in Event.MATERIAL_FIELDS}
    closed_before = sheet.registration_closes_at
    sheet.title, sheet.location, sheet.summary = data["title"], data["location"], data["summary"]
    sheet.starts_at, sheet.ends_at = form.moments()
    sheet.all_day, sheet.time_note, sheet.is_sample = not data["start"], data["time_note"], data["is_sample"]
    closes = data.get("closes")
    if closes and closed_before and closed_before.astimezone(local_tz()).date() == closes:
        closes = min(closed_before, sheet.starts_at)  # keep the exact hour set in the sheet builder
    elif closes:
        closes = min(alerts.at(closes, time(23, 59)), sheet.starts_at)
    sheet.registration_closes_at = closes or None
    sheet.is_published = publish or sheet.is_published
    sheet.save()
    choices.instance = sheet
    position = sheet.slots.aggregate(last=Max("position"))["last"]
    for slot in choices.save(commit=False):
        if slot._state.adding:
            position = 0 if position is None else position + 1
            slot.position = position
        slot.event = sheet
        slot.save()
    for slot in choices.deleted_objects:
        slot.delete()
    if new:
        return sheet, 0
    for pk in sheet.slots.values_list("pk", flat=True):
        services.refresh_slot(pk)  # more places may be free for the waiting list
    return sheet, services.notify_event_update(sheet, [n for n in before if getattr(sheet, n) != before[n]], sheet.status)


def page_time(form, data):
    """The time shown on the page when there is no signup sheet to take it from."""
    start, end = form.moments()
    return Event(starts_at=start, ends_at=end, all_day=not data["start"], time_note=data["time_note"]).time_label[:80]


def write_page(page, sheet, form, user, publish, week):
    data = form.cleaned_data
    new = page.pk is None
    page.title, page.summary, page.image = data["title"], data["summary"], data["image"]
    page.date, page.time, page.location = data["date"], page_time(form, data), data["location"]
    page.is_sample, page.signup_slug = data["is_sample"], sheet.slug if sheet else ""
    if "details" in form.fields:
        text = data["details"]
        empty = not strip_tags(text).strip()
        page.body = [] if empty else [("paragraph", RichText(text))]
    page.__dict__.pop("sheet", None)
    page.follow_sheet()
    if new:
        page.live = False
        week.add_child(instance=page)
    revision = page.save_revision(user=user, log_action=True)
    if publish:
        revision.publish(user=user)
    return EventPage.objects.get(pk=page.pk)


def write_reminder(page, wanted, user):
    current = reminder_for(page)
    if wanted and not current:
        plan = ScheduledAlert(title=page.title[:80], event_page=page, days_before=1, at_time=REMINDER_TIME, created_by=user)
        plan.next_at = alerts.next_time(plan, timezone.now())
        plan.save()
        return plan
    if current and not wanted:
        current.delete()
        return None
    if current and current.title != page.title[:80]:
        current.title = page.title[:80]
        current.save()
    return current


# ---------------------------------------------------------------- screens


def places(sheets):
    """Adds taken, waiting and total to each sheet. Counts only, never names."""
    pks = [sheet.pk for sheet in sheets]
    S = Registration.Status
    counts = {row["event"]: row for row in Registration.objects.filter(event__in=pks).values("event").annotate(
        taken=Count("pk", filter=Q(status__in=Registration.HOLDING)), waiting=Count("pk", filter=Q(status=S.WAITLISTED)))}
    totals = dict(Slot.objects.filter(event__in=pks, is_active=True).order_by().values("event").annotate(
        total=Sum("capacity")).values_list("event", "total"))
    for sheet in sheets:
        row = counts.get(sheet.pk, {})
        sheet.taken, sheet.waiting, sheet.total = row.get("taken", 0), row.get("waiting", 0), totals.get(sheet.pk, 0)


def event_rows(user, past=False, limit=None):
    """Event pages and dated signup sheets without a page, in one list."""
    today = prague_today()
    pages = list(EventPage.objects.filter(**{"date__lt" if past else "date__gte": today}).order_by("-date" if past else "date")[:100])
    sheets = {s.slug: s for s in Event.objects.filter(is_template=False)}
    attached = set(EventPage.objects.exclude(signup_slug="").values_list("signup_slug", flat=True))
    rows = []
    for page in pages:
        page.sheet = sheets.get(page.signup_slug)
        rows.append({"date": page.date, "time": page.time, "title": page.title, "page": page, "sheet": page.sheet,
                     "live": page.live, "canceled": page.canceled, "sample": page.is_sample,
                     "link": f"page:{page.pk}", "edit": reverse("event_desk_edit", args=[page.pk])})
    for sheet in sheets.values():
        day = sheet.local_starts_at.date()
        if not sheet.standalone and sheet.slug not in attached and (day < today) == past:
            rows.append({"date": day, "time": sheet.time_label, "title": sheet.title, "page": None, "sheet": sheet,
                         "live": sheet.is_published, "canceled": sheet.is_canceled, "sample": sheet.is_sample,
                         "link": f"sheet:{sheet.pk}", "edit": reverse("signup_sheets_edit", args=[sheet.pk])})
    rows = sorted(rows, key=lambda row: (row["date"], row["title"]), reverse=past)[:limit]
    decorate(rows, user)
    return rows


def decorate(rows, user):
    places([row["sheet"] for row in rows if row["sheet"]])
    names = set(organizer_events_for(user).values_list("pk", flat=True)) if user.has_perm("events.view_attendees") else set()
    plans = {}
    for plan in ScheduledAlert.objects.filter(next_at__isnull=False, paused=False).order_by("-next_at"):
        plans[f"page:{plan.event_page_id}" if plan.event_page_id else f"sheet:{plan.event_id}"] = plan.next_at
    for row in rows:
        row["names"] = bool(row["sheet"] and row["sheet"].pk in names)
        row["reminder"] = plans.get(row.get("link"))
        row["alert"] = (new_alert_url(link=row["link"], title=row["title"][:80])
                        if row.get("link") and row["live"] and not row["canceled"] and alerts.can_send(user) else "")


def week_for(user):
    week = WeekPage.objects.first()
    return week if week and week.permissions_for_user(user).can_add_subpage() else None


@desk_view
@require_safe
def index(request):
    past = request.GET.get("past") == "1"
    alerts.follow_events(timezone.now())
    forms_only = [{"sheet": s, "title": s.title, "live": s.is_published, "canceled": s.is_canceled, "sample": s.is_sample,
                   "edit": reverse("signup_sheets_edit", args=[s.pk])}
                  for s in Event.objects.filter(is_template=False, standalone=True).order_by("title")]
    decorate(forms_only, request.user)
    return render(request, "church/desk/events.html", {
        "rows": event_rows(request.user, past), "past": past, "forms": [] if past else forms_only,
        "can_add": bool(week_for(request.user)), "sees_names": request.user.has_perm("events.view_attendees")})


def _render(request, page, sheet, form, choices, may_publish, status=200):
    return render(request, "church/desk/event_form.html", {
        "form": form, "choices": choices, "may_publish": may_publish, "page": page, "sheet": sheet,
        "taken": sheet.registrations.filter(status__in=Registration.ACTIVE).count() if sheet else 0,
        "media": form.media}, status=status)


@desk_view
@require_http_methods(["GET", "HEAD", "POST"])
def edit(request, pk=None):
    week = None
    if pk:
        saved = get_object_or_404(EventPage, pk=pk)
        allowed = saved.permissions_for_user(request.user)
        may_publish = allowed.can_publish()
        if not allowed.can_edit() or saved.live and not may_publish:
            raise PermissionDenied
    else:
        week = week_for(request.user)
        if week is None:
            messages.error(request, "Events live under the “This week” page, which you can’t add to.")
            return redirect("event_desk")
        may_publish = week.permissions_for_user(request.user).can_publish_subpage()

    with transaction.atomic():
        if pk:
            # Lock in the same order as the sheet builder: sheet, then its slots.
            page = EventPage.objects.select_for_update(of=("self",)).get(pk=pk)
            page = page.get_latest_revision_as_object()
            sheet = Event.objects.select_for_update(no_key=True).filter(slug=page.signup_slug, is_template=False).first() \
                if page.signup_slug else None
            if sheet and sheet.standalone:
                messages.info(request, "This event uses a signup form without a date, so edit it on the full page.")
                return redirect("wagtailadmin_pages:edit", pk)
        else:
            page, sheet = EventPage(), None
        initial = {**initial_for(page, sheet), "version": version_of(page, sheet)} if pk else {
            "location": "Maják Center", "remind": False}
        if request.method != "POST":
            form = EventDeskForm(initial=initial, page=page if pk else None, sheet=sheet, user=request.user)
            return _render(request, page if pk else None, sheet, form, bind_choices(sheet), may_publish)

        locked = {s.pk: s for s in Slot.objects.select_for_update().filter(event=sheet)} if sheet else {}
        form = EventDeskForm(request.POST, initial=initial, page=page if pk else None, sheet=sheet, user=request.user)
        choices = bind_choices(sheet, request.POST)
        valid = form.is_valid()
        wants_signup = form.cleaned_data.get("signup") if hasattr(form, "cleaned_data") else request.POST.get("signup")
        if wants_signup:
            valid = choices.is_valid() and valid
            valid = valid and builder.check_held_places(choices, locked)
        elif valid and sheet and sheet.registrations.filter(status__in=Registration.ACTIVE).exists():
            form.add_error("signup", "People have already signed up. Cancel the event, or set the last day to sign up, instead.")
            valid = False
        if valid and pk and form.cleaned_data["version"] != initial["version"]:
            form.add_error(None, "Someone else changed this event while you had it open. Open it again to see "
                                 "their version, then make your change.")
            valid = False
        publish = request.POST.get("action") == "publish" or bool(pk and saved.live)
        if publish and not may_publish:
            raise PermissionDenied
        if not valid:
            return _render(request, page if pk else None, sheet, form, choices, may_publish, status=400)

        told = 0
        old_sheet = sheet
        if wants_signup:
            sheet, told = write_sheet(sheet, form.cleaned_data, form, choices, publish)
        elif sheet:
            Event.objects.filter(pk=sheet.pk).update(is_published=False)
            sheet = None
        page = write_page(page, sheet, form, request.user, publish, week)
        if old_sheet and not sheet:
            messages.info(request, "Signups are turned off. The empty signup sheet is kept as a draft under Signup sheets.")
        if "remind" in form.fields:
            plan = write_reminder(page, form.cleaned_data["remind"], request.user)
            if plan and not plan.next_at and not plan.last_sent_at:
                messages.warning(request, "18:00 the day before has already passed, so no reminder will be sent.")
            transaction.on_commit(ticker.nudge)

    buttons = []
    if page.live:
        buttons.append(button(page.url, "See it on the website", new_window=True))
        if alerts.can_send(request.user) and not page.canceled:
            buttons.append(button(new_alert_url(link=f"page:{page.pk}", title=page.title[:80]), "Send an alert about it"))
    text = f"“{page.title}” is {'published' if not pk or not saved.live else 'updated'}." if page.live else f"“{page.title}” is saved as a draft."
    if told:
        text += f" {told} {'person who' if told == 1 else 'people who'} signed up will be emailed the new details."
    success(request, text, buttons=buttons)
    return redirect("event_desk")


@desk_view
@require_http_methods(["GET", "HEAD", "POST"])
def cancel(request, pk):
    """Call an event off, or bring it back. The page stays up, clearly marked."""
    page = get_object_or_404(EventPage, pk=pk)
    if not page.permissions_for_user(request.user).can_publish():
        raise PermissionDenied
    restoring = page.canceled
    people = page.sheet.registrations.filter(status__in=Registration.ACTIVE).count() if page.sheet else 0
    if request.method == "POST":
        with transaction.atomic():
            told = 0
            sheet = Event.objects.select_for_update(no_key=True).filter(slug=page.signup_slug).first() if page.signup_slug else None
            if sheet and not sheet.standalone:
                previous = sheet.status
                sheet.status = Event.Status.SCHEDULED if restoring else Event.Status.CANCELED
                sheet.save()
                told = services.notify_event_update(sheet, ["status"], previous)
            draft = page.get_latest_revision_as_object()
            draft.called_off = not restoring
            revision = draft.save_revision(user=request.user, log_action=True)
            if page.live:
                EventPage.objects.filter(pk=page.pk).update(called_off=not restoring)
                if not page.has_unpublished_changes:
                    revision.publish(user=request.user)
        if restoring:
            messages.success(request, f"“{page.title}” is back on."
                             + (" Nobody was emailed, so send an alert or write to the people who signed up." if people else ""))
        else:
            messages.success(request, f"“{page.title}” is canceled." + (
                f" {told} {'person' if told == 1 else 'people'} who signed up will be emailed." if told else ""))
        return redirect("event_desk")
    return render(request, "church/desk/cancel.html", {"page": page, "people": people, "restoring": restoring})


@desk_view
@require_safe
def signups(request, slug):
    if not request.user.has_perm("events.view_attendees"):
        raise PermissionDenied
    event = get_object_or_404(organizer_events_for(request.user), slug=slug)
    response = render(request, "church/desk/signups.html", attendee_context(request, event))
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


urlpatterns = [
    path("", index, name="event_desk"),
    path("add/", edit, name="event_desk_add"),
    path("<int:pk>/", edit, name="event_desk_edit"),
    path("<int:pk>/cancel/", cancel, name="event_desk_cancel"),
    path("signups/<slug:slug>/", signups, name="event_desk_signups"),
]
