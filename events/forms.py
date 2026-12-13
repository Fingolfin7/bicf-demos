import uuid

from django import forms
from django.conf import settings


class RegistrationForm(forms.Form):
    slot = forms.ChoiceField(widget=forms.RadioSelect, label="Choose an option")
    name = forms.CharField(max_length=200, label="Your name")
    email = forms.EmailField(max_length=254, label="Email")
    phone = forms.CharField(max_length=50, required=False, label="Phone (optional)")
    notes = forms.CharField(
        max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 3}), label="Anything we should know? (optional)"
    )
    consent = forms.BooleanField(
        label="I agree that BICF stores my name and contact details to organize this event and contact me about it."
    )
    submission_key = forms.UUIDField(widget=forms.HiddenInput)
    # Honeypot: real people leave this empty.
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, slots=(), **kwargs):
        kwargs.setdefault("initial", {}).setdefault("submission_key", uuid.uuid4())
        super().__init__(*args, **kwargs)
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
