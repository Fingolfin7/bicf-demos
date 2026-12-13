import re
import uuid
from datetime import date
from decimal import Decimal

from django import forms
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator

# Limits for organizer-defined questions, so a visitor cannot store excessive data.
MAX_QUESTIONS = 50
MAX_OPTIONS = 100
MAX_OPTION_LENGTH = 200
TEXT_MAX_LENGTH = 500
TEXTAREA_MAX_LENGTH = 4000
NUMBER_LIMIT = Decimal(10) ** 9
DATE_MIN, DATE_MAX = date(1900, 1, 1), date(2100, 12, 31)

QUESTION_KINDS = ("text", "textarea", "select", "checkbox", "date", "number")

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value, multiline=False):
    """Drop control characters (they break spreadsheets) and keep single-line answers on one line."""
    value = _CONTROL.sub("", value or "")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not multiline:
        value = " ".join(value.split("\n"))
    return value.strip()


def format_number(value):
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _question_field(kind, label, required, help_text, options):
    common = {"label": label, "required": required, "help_text": help_text}
    if kind == "textarea":
        return forms.CharField(max_length=TEXTAREA_MAX_LENGTH, widget=forms.Textarea(attrs={"rows": 3}), **common)
    if kind == "select":
        return forms.ChoiceField(choices=[("", "Choose…")] + [(o, o) for o in options], **common)
    if kind == "checkbox":
        return forms.BooleanField(**common)
    if kind == "date":
        return forms.DateField(
            widget=forms.DateInput(
                format="%Y-%m-%d", attrs={"type": "date", "min": DATE_MIN.isoformat(), "max": DATE_MAX.isoformat()}
            ),
            input_formats=["%Y-%m-%d"],
            validators=[MinValueValidator(DATE_MIN), MaxValueValidator(DATE_MAX)],
            **common,
        )
    if kind == "number":
        return forms.DecimalField(
            max_digits=16, decimal_places=6, min_value=-NUMBER_LIMIT, max_value=NUMBER_LIMIT,
            widget=forms.NumberInput(attrs={"step": "any", "inputmode": "decimal"}), **common,
        )
    return forms.CharField(max_length=TEXT_MAX_LENGTH, **common)


class RegistrationForm(forms.Form):
    slot = forms.ChoiceField(widget=forms.RadioSelect, label="Choose an option")
    name = forms.CharField(max_length=200, label="Your name", widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(max_length=254, label="Email", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    phone = forms.CharField(max_length=50, required=False, label="Phone (optional)",
                            widget=forms.TextInput(attrs={"autocomplete": "tel"}))
    notes = forms.CharField(
        max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 3}), label="Anything we should know? (optional)"
    )
    consent = forms.BooleanField(
        label="I agree that BICF stores my name and contact details to organize this event and contact me about it."
    )
    submission_key = forms.UUIDField(widget=forms.HiddenInput)
    # Honeypot: real people leave this empty.
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, slots=(), questions=(), consent_label=None, **kwargs):
        kwargs.setdefault("initial", {}).setdefault("submission_key", uuid.uuid4())
        super().__init__(*args, **kwargs)
        if consent_label:
            # The exact wording shown is also stored with the registration.
            self.fields["consent"].label = consent_label
            self.fields["consent"].widget.attrs["aria-describedby"] = "privacy-notice"
        self.fields["consent"].initial = False  # never ticked in advance
        choices = []
        for s in slots:
            label = s["label"]
            if s["full"]:
                label += " – full, join the waitlist" if s["waitlist_enabled"] else " – full"
            else:
                label += f" – {s['remaining']} place{'s' if s['remaining'] != 1 else ''} left"
            choices.append((s["key"], label))
        self.fields["slot"].choices = choices
        self.slots = {s["key"]: s for s in slots}
        if len(choices) == 1:
            self.fields["slot"].initial = choices[0][0]
        if settings.STAGING:
            self.fields["email"].widget.attrs["placeholder"] = "name@example.test"
        self._questions = self._add_questions(questions)

    def _add_questions(self, questions):
        """Add organizer questions (saved or unsaved FormField objects) after the fixed fields."""
        added, seen = [], set()
        for question in questions:
            if len(added) >= MAX_QUESTIONS:
                break
            if not getattr(question, "is_active", True):
                continue
            kind = question.kind if question.kind in QUESTION_KINDS else "text"
            key = uuid.UUID(str(question.key)) if getattr(question, "key", None) else uuid.uuid4()
            if key in seen:
                continue
            options = []
            if kind == "select":
                options = list(dict.fromkeys(
                    o for o in (clean_text(o)[:MAX_OPTION_LENGTH] for o in question.options) if o
                ))[:MAX_OPTIONS]
                if not options:
                    continue  # an empty list cannot be answered
            seen.add(key)
            name = f"q_{key.hex}"
            field = _question_field(kind, question.label, bool(question.required), question.help_text or "", options)
            field.kind = kind
            field.question_key = str(key)
            self.fields[name] = field
            added.append((name, str(key), kind))
        return added

    @property
    def extra_questions(self):
        """Bound fields for the organizer's questions, in order."""
        return [self[name] for name, _key, _kind in self._questions]

    @property
    def single_slot(self):
        choices = self.fields["slot"].choices
        return choices[0][0] if len(choices) == 1 else None

    def answers(self):
        """``{question key: string}`` for every question, including blank and unchecked ones."""
        out = {}
        for name, key, kind in self._questions:
            value = self.cleaned_data.get(name)
            if kind == "checkbox":
                out[key] = "yes" if value else "no"
            elif value in (None, ""):
                out[key] = ""
            elif kind == "date":
                out[key] = value.isoformat()
            elif kind == "number":
                out[key] = format_number(value)
            else:
                out[key] = clean_text(str(value), multiline=kind == "textarea")
        return out

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if settings.STAGING and not email.endswith("@example.test"):
            raise forms.ValidationError("Use a fictional address ending in @example.test for this preview.")
        return email

    def clean_slot(self):
        key = self.cleaned_data["slot"]
        info = self.slots.get(key)
        if info and info["full"] and not info["waitlist_enabled"]:
            raise forms.ValidationError("This option is full. Please choose another.")
        return key

    def clean_website(self):
        if self.cleaned_data.get("website"):
            raise forms.ValidationError("Please leave this field empty.")
        return ""
