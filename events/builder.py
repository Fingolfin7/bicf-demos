"""Signup sheet builder inside the Wagtail admin (/admin/signup-sheets/).

An ``Event`` is the signup sheet; its ``Slot`` rows are the choices and its
``FormField`` rows (``event.questions``) are extra questions. Registrations are
never listed here. Saving an existing sheet runs in one transaction that locks
the sheet and its slots, so capacity and deletion checks see the same held
counts as concurrent signups (see ``services._lock_slot``).
"""

from functools import wraps

from django import forms
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.db import IntegrityError, transaction
from django.forms.models import BaseInlineFormSet, inlineformset_factory
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import conf, privacy, services
from .admin import RESERVED_SLUGS
from .forms import MAX_QUESTIONS, RegistrationForm
from .models import Event, FormField, Slot

# Shown behind "More options"; opened when one of them has an error.
MORE_OPTIONS = ("registration_closes_at", "time_note", "slug", "status", "all_day", "is_sample", "is_template",
                "summary", "description", "sensitive")
ACTIONS = ("save", "publish", "unpublish", "preview")
DT_FORMAT = "%Y-%m-%dT%H:%M"
# Definitions copied when duplicating; dates are shifted, flags are reset.
COPY_FIELDS = ("summary", "intro", "description", "location", "all_day", "time_note", "image",
               "is_sample", "standalone", "privacy_purpose", "sensitive")
SLOT_COPY = ("label", "note", "capacity", "waitlist_enabled", "is_active", "position")
QUESTION_COPY = ("label", "kind", "choices", "help_text", "required", "position", "is_active")


# ---------------------------------------------------------------- access


def can_build(user):
    if not (user.is_authenticated and user.is_active):
        return False
    if user.is_superuser:
        return True
    return user.has_perm("wagtailadmin.access_admin") and (
        user.has_perm("church.change_group") or user.has_perm("events.change_event")
    )


def builder_view(view):
    """Permission check, no caching, and Prague time regardless of admin profile settings."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not can_build(request.user):
            return HttpResponseForbidden("You need signup sheet editing access.")
        with timezone.override(conf.local_tz()):
            return view(request, *args, **kwargs)

    return never_cache(wrapped)


# ---------------------------------------------------------------- forms


def _dt_widget():
    return forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_FORMAT)


def _validate_new_slug(slug):
    if slug in RESERVED_SLUGS:
        raise forms.ValidationError("This address is reserved. Please choose another.")
    if Event.objects.filter(slug=slug).exists():
        raise forms.ValidationError("Another sheet already uses this address.")
    return slug


class SheetForm(forms.ModelForm):
    class Meta:
        model = Event
        fields = ["title", "slug", "is_template", "is_sample", "standalone", "status", "privacy_purpose", "sensitive",
                  "starts_at", "ends_at", "all_day", "time_note", "location", "registration_closes_at",
                  "intro", "summary", "description"]
        widgets = {
            "starts_at": _dt_widget(), "ends_at": _dt_widget(), "registration_closes_at": _dt_widget(),
            "intro": forms.Textarea(attrs={"rows": 3}), "summary": forms.Textarea(attrs={"rows": 2}),
            "description": forms.Textarea(attrs={"rows": 4}),
        }
        labels = {
            "title": "What is it for?",
            "standalone": "This is a form or rota, not an event",
            "starts_at": "Starts",
            "location": "Where",
            "intro": "Message above the form",
            "registration_closes_at": "Close signups early",
            "slug": "Web address",
            "ends_at": "Ends",
            "all_day": "All day",
            "time_note": "Say the time in words instead",
            "summary": "Short description",
            "description": "Longer description",
            "privacy_purpose": "Why you need the answers",
            "is_template": "Save as a template to copy from",
            "is_sample": "This is only a test",
        }
        help_texts = {
            "standalone": "People can fill it in until the date below. It doesn’t appear in the calendar.",
            "intro": "",
            "slug": "The part after /signup/. Leave it empty and we’ll make one from the title. It can’t change later.",
            "all_day": "",
            "time_note": "For example “after the service”.",
            "privacy_purpose": "Finish the sentence “We use your answers …”, for example “to plan the picnic rota”. People see it when they sign up.",
            "is_template": "A template is never published. Copy it whenever you need a new sheet.",
            "is_sample": "It gets a clear “sample” label on the website.",
            "status": "If you choose Canceled, everyone who signed up is emailed.",
            "registration_closes_at": "Leave empty to keep signups open until the event starts.",
        }

    def __init__(self, *args, action="save", **kwargs):
        super().__init__(*args, **kwargs)
        self.action = action
        self.fields["starts_at"].help_text = "Brno time."
        if self["standalone"].value():
            self.fields["starts_at"].label = "Open until"
        if self.instance.sensitive:
            self.fields["sensitive"].disabled = True
            self.fields["sensitive"].help_text = "Only a superuser in Staff can lift this restriction."
        if self.instance.pk:
            # Disabled fields ignore submitted data, so a tampered slug is never saved.
            self.fields["slug"].disabled = True
            self.fields["slug"].help_text = "This can’t change, because people may already have the link."
        else:
            self.fields["slug"].required = False

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        if self.instance.pk:
            return self.instance.slug
        if not slug:
            return free_slug(self.cleaned_data.get("title", ""))
        if slug in RESERVED_SLUGS:
            raise forms.ValidationError("This address is reserved. Please choose another.")
        return slug

    def clean(self):
        data = super().clean()
        if data.get("standalone"):
            data.update(ends_at=None, all_day=False, time_note="")
        for name in ("starts_at", "ends_at", "registration_closes_at"):
            # The minute-precision input must not turn an untouched date into a "change" notice.
            old, new = getattr(self.instance, name), data.get(name)
            if old and new and new == old.replace(second=0, microsecond=0):
                data[name] = old
        start, end, closes = data.get("starts_at"), data.get("ends_at"), data.get("registration_closes_at")
        if start and end and end < start:
            self.add_error("ends_at", "The end must be after the start.")
        if start and closes and closes > start:
            self.add_error("registration_closes_at", "Signups must close before the start.")
        if data.get("is_template"):
            if self.action == "publish":
                self.add_error("is_template", "Templates cannot be published. Untick this or duplicate it.")
            if self.instance.pk and not self.instance.is_template and self.instance.registrations.exists():
                self.add_error("is_template", "This sheet has signups. Duplicate it as a template instead.")
        return data


class SlotForm(forms.ModelForm):
    class Meta:
        model = Slot
        fields = ["label", "note", "capacity", "waitlist_enabled", "is_active", "position"]
        widgets = {"capacity": forms.NumberInput(attrs={"min": 0, "inputmode": "numeric"}),
                   "position": forms.NumberInput(attrs={"min": 0, "data-position": ""})}
        labels = {"label": "What people sign up for", "capacity": "Places", "note": "Note",
                  "waitlist_enabled": "Keep a waiting list when it’s full", "is_active": "Show this choice"}
        help_texts = {"is_active": ""}


class QuestionForm(forms.ModelForm):
    class Meta:
        model = FormField
        fields = ["label", "kind", "choices", "help_text", "required", "is_active", "position"]
        widgets = {"choices": forms.Textarea(attrs={"rows": 3}),
                   "position": forms.NumberInput(attrs={"min": 0, "data-position": ""})}
        labels = {"label": "Question", "kind": "Type of answer", "choices": "Options", "help_text": "Hint under the question",
                  "required": "People must answer", "is_active": "Ask this question"}
        help_texts = {"choices": "One per line.", "is_active": ""}


class SheetFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        # A stale tab must not silently skip, duplicate or move another sheet's
        # rows. Deleted rows still have to appear in the original set.
        original = {str(pk) for pk in self.get_queryset().values_list("pk", flat=True)}
        submitted = [self.data.get(f.add_prefix("id")) for f in self.initial_forms]
        if (len(submitted) != len(original) or set(submitted) != original
                or any(self.data.get(f.add_prefix("id")) for f in self.extra_forms)):
            raise forms.ValidationError("The sheet has changed. Reload it before saving.")

    def kept_forms(self):
        """Valid forms that will be saved (not deleted, not untouched blank rows)."""
        return [f for f in self.forms
                if getattr(f, "cleaned_data", None) and not self._should_delete_form(f)
                and (f.instance.pk or f.has_changed())]


class SlotFormSet(SheetFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        if not any(f.cleaned_data.get("is_active") for f in self.kept_forms()):
            raise forms.ValidationError("Add at least one choice for people to pick.")


_formset_options = dict(extra=0, can_delete=True, max_num=50, validate_max=True, absolute_max=100)
SlotFormSetFactory = inlineformset_factory(Event, Slot, form=SlotForm, formset=SlotFormSet, **_formset_options)
QuestionFormSetFactory = inlineformset_factory(
    Event, FormField, form=QuestionForm, formset=SheetFormSet, fk_name="event",
    **{**_formset_options, "max_num": MAX_QUESTIONS}
)


def bind_forms(event, data=None, action="save"):
    sheet = SheetForm(data, instance=event, action=action)
    slots = SlotFormSetFactory(data, instance=event, prefix="slots",
                               queryset=Slot.objects.order_by("position", "pk"))
    questions = QuestionFormSetFactory(data, instance=event, prefix="questions",
                                       queryset=FormField.objects.order_by("position", "pk"))
    if data is None and not event.pk:
        slots.extra = 1  # start a new sheet with one empty slot row
    return sheet, slots, questions


def check_held_places(slots, locked):
    """Run while holding the slot locks: capacity >= held places; no deleting slots with signups."""
    ok = True
    for form in slots.initial_forms:
        slot = locked.get(form.instance.pk)
        if slot is None or not getattr(form, "cleaned_data", None):
            continue
        if slots._should_delete_form(form):
            if slot.registrations.exists():
                form.add_error(None, "People have already signed up for this, so it cannot be removed. "
                                     "Untick “Show this choice” to hide it instead.")
                ok = False
            continue
        held = services.held_count(slot)
        capacity = form.cleaned_data.get("capacity")
        if capacity is not None and capacity < held:
            form.add_error("capacity", f"{held} place{'s are' if held != 1 else ' is'} already taken, "
                                       "so capacity cannot be lower.")
            ok = False
    return ok


def published_state(action, was_published, is_template):
    if is_template or action == "unpublish":
        return False
    return True if action == "publish" else was_published


# ---------------------------------------------------------------- preview


def build_preview(event, slot_rows, questions):
    """Read-only public form from (possibly unsaved) slots and questions. Never submittable."""
    held = {s.pk: services.held_count(s) for s in event.slots.all()} if event.pk else {}
    slots = []
    for s in sorted(slot_rows, key=lambda s: s.position):
        if not s.is_active:
            continue
        taken = held.get(s.pk, 0)
        slots.append({"label": s.label, "key": str(s.key), "note": s.note, "capacity": s.capacity,
                      "remaining": max(s.capacity - taken, 0), "full": taken >= s.capacity,
                      "waitlist_enabled": s.waitlist_enabled})
    active = sorted((q for q in questions if q.is_active), key=lambda q: q.position)
    notice = privacy.current_notice(event, active)
    form = RegistrationForm(slots=slots, questions=active, prefix="preview", consent_label=notice.consent_wording)
    for field in form.fields.values():
        field.disabled = True
    return {"event": event, "form": form, "slots": slots, "notice": notice}


def saved_preview(event):
    slots = list(event.slots.all())
    questions = list(event.questions.all())
    return build_preview(event, slots, questions)


# ---------------------------------------------------------------- duplicate


class DuplicateForm(forms.Form):
    title = forms.CharField(max_length=200)
    slug = forms.SlugField(max_length=100, label="Web address", help_text="The part after /signup/. It can’t change later.")
    starts_at = forms.DateTimeField(widget=_dt_widget(), label="New date",
                                    help_text="For a form or rota, the last moment to fill it in. Other dates move by the same amount.")
    as_template = forms.BooleanField(required=False, label="Save the copy as a template")

    def clean_slug(self):
        return _validate_new_slug(self.cleaned_data["slug"])


def free_slug(base):
    base = (slugify(base) or "sheet")[:90]
    slug, n = base, 1
    while slug in RESERVED_SLUGS or Event.objects.filter(slug=slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


@transaction.atomic
def duplicate_sheet(source, *, title, slug, starts_at, as_template):
    """Copy definitions only: never registrations, keys or publication state."""
    shift = starts_at - source.starts_at
    copy = Event.objects.create(
        title=title, slug=slug, starts_at=starts_at,
        ends_at=source.ends_at + shift if source.ends_at else None,
        registration_closes_at=source.registration_closes_at + shift if source.registration_closes_at else None,
        is_template=as_template, is_published=False, status=Event.Status.SCHEDULED,
        **{f: getattr(source, f) for f in COPY_FIELDS},
    )
    # New rows get fresh UUID keys from the model defaults.
    Slot.objects.bulk_create(Slot(event=copy, **{f: getattr(s, f) for f in SLOT_COPY})
                             for s in source.slots.all())
    FormField.objects.bulk_create(FormField(event=copy, **{f: getattr(q, f) for f in QUESTION_COPY})
                                  for q in source.questions.all())
    return copy


# ---------------------------------------------------------------- views


@builder_view
@require_http_methods(["GET", "HEAD"])
def index(request):
    return render(request, "events/builder/index.html", {
        "sheets": Event.objects.filter(is_template=False).order_by("-starts_at", "-pk"),
        "templates": Event.objects.filter(is_template=True).order_by("title", "pk"),
    })


@builder_view
@require_http_methods(["GET", "HEAD", "POST"])
def edit(request, pk=None):
    event = get_object_or_404(Event, pk=pk) if pk else Event(is_published=False)
    preview = None
    if request.method != "POST":
        sheet, slots, questions = bind_forms(event)
        return _render_editor(request, event, sheet, slots, questions)

    action = request.POST.get("action")
    action = action if action in ACTIONS else "save"
    if action == "preview":
        sheet, slots, questions = bind_forms(event, request.POST, action)
        if _all_valid(sheet, slots, questions):
            preview = build_preview(sheet.instance, [f.instance for f in slots.kept_forms()],
                                    [f.instance for f in questions.kept_forms()])
        return _render_editor(request, event, sheet, slots, questions, preview=preview)

    is_new = event.pk is None
    saved = False
    try:
        with transaction.atomic():
            locked = {}
            if not is_new:
                # NO KEY UPDATE lets concurrent signups insert registrations (FK share lock)
                # while they hold their slot lock, so this order cannot deadlock.
                event = Event.objects.select_for_update(no_key=True).get(pk=event.pk)
                locked = {s.pk: s for s in Slot.objects.select_for_update().filter(event=event)}
            before = {f: getattr(event, f) for f in Event.MATERIAL_FIELDS}
            previous_status, was_published = event.status, event.is_published
            sheet, slots, questions = bind_forms(event, request.POST, action)
            if _all_valid(sheet, slots, questions) and check_held_places(slots, locked):
                event = sheet.save(commit=False)
                event.is_published = published_state(action, was_published, event.is_template)
                event.save()
                slots.save()
                questions.save()
                saved = True
    except IntegrityError:
        sheet.add_error("slug", "Another sheet already uses this address.")

    if not saved:
        return _render_editor(request, event, sheet, slots, questions, status=400)

    if not is_new:
        for slot_pk in event.slots.values_list("pk", flat=True):
            services.refresh_slot(slot_pk)  # capacity may have grown: offer places to the waitlist
        changed = [f for f in Event.MATERIAL_FIELDS if getattr(event, f) != before[f]]
        count = services.notify_event_update(event, changed, previous_status)
        if count:
            messages.info(request, f"{count} change notice{'s' if count != 1 else ''} queued for people signed up.")
    if event.is_template:
        state = "Template saved. Templates are never published."
    elif event.is_published:
        state = "Published." if action == "publish" else "Saved. The sheet is live."
    else:
        state = "Unpublished." if action == "unpublish" and was_published else "Draft saved."
    messages.success(request, f"“{event.title}”: {state}")
    return redirect("signup_sheets_edit", pk=event.pk)


def _all_valid(*parts):
    return all([p.is_valid() for p in parts])  # list: validate everything so all errors show


def _render_editor(request, event, sheet, slots, questions, preview=None, status=200):
    has_errors = bool(sheet.errors or slots.total_error_count() or questions.total_error_count()
                      or any(f.errors for f in slots.forms))
    return render(request, "events/builder/edit.html", {
        "event": event, "sheet": sheet, "slots": slots, "questions": questions,
        "preview": preview, "has_errors": has_errors and sheet.is_bound,
        "is_new": event.pk is None,
        "more_open": any(f in sheet.errors for f in MORE_OPTIONS),
    }, status=status)


@builder_view
@require_http_methods(["GET", "HEAD"])
def preview(request, pk):
    event = get_object_or_404(Event, pk=pk)
    return render(request, "events/builder/preview.html", {"preview": saved_preview(event), "event": event})


@builder_view
@require_http_methods(["GET", "HEAD", "POST"])
def duplicate(request, pk):
    source = get_object_or_404(Event, pk=pk)
    if request.method == "POST":
        form = DuplicateForm(request.POST)
        if form.is_valid():
            try:
                copy = duplicate_sheet(source, **form.cleaned_data)
            except IntegrityError:  # someone took the address a moment ago
                form.add_error("slug", "Another sheet already uses this address.")
            else:
                kind = "template" if copy.is_template else "draft sheet"
                messages.success(request, f"Created “{copy.title}” as a {kind}. Nothing was published.")
                return redirect("signup_sheets_edit", pk=copy.pk)
    else:
        title = source.title if source.is_template else f"{source.title} (copy)"
        future = source.starts_at if source.starts_at > timezone.now() else None
        form = DuplicateForm(initial={"title": title, "slug": free_slug(title), "starts_at": future,
                                      "as_template": False})
    return render(request, "events/builder/duplicate.html", {"source": source, "form": form},
                  status=400 if form.errors else 200)


urlpatterns = [
    path("", index, name="signup_sheets_index"),
    path("add/", edit, name="signup_sheets_add"),
    path("<int:pk>/", edit, name="signup_sheets_edit"),
    path("<int:pk>/preview/", preview, name="signup_sheets_preview"),
    path("<int:pk>/duplicate/", duplicate, name="signup_sheets_duplicate"),
]
