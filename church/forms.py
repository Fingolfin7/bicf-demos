"""The contact form and the prayer box.

Both store each submission in the database before anything else happens,
and the page only says "sent" after that save has committed. Messages are
read in the Wagtail admin by the people allowed to (see setup_church_roles).
An optional email notifier can be plugged in with settings.CHURCH_FORM_NOTIFIER.
"""

import logging

from django import forms
from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)

REQUIRED = "Fill in this field."
EMAIL = "Enter an email address like name@example.com."

MEET_TOPIC = "Please meet me outside and show me in"


class CrossroadsForm(forms.Form):
    kind = ""
    title = ""
    intro = ""
    submit_label = "Send"
    success_title = "Thank you"
    success_message = ""
    consent_text = ""
    widths = {}

    consent = forms.BooleanField(required=True, error_messages={"required": "Tick this box so we’re allowed to read your message."})
    # Spam trap: hidden from people, bots fill it in.
    website = forms.CharField(required=False, label="Leave this empty")

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("auto_id", f"bf-{self.kind}-%s")
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            fid = self.auto_id % name
            described = [f"{fid}-help"] if field.help_text else []
            described.append(f"{fid}-err")
            field.widget.attrs["aria-describedby"] = " ".join(described)
            field.width = self.widths.get(name, "full")
            field.client_error = EMAIL if isinstance(field, forms.EmailField) else REQUIRED
            if name not in ("consent", "website"):
                field.widget.attrs["class"] = "bf-input"
                field.error_messages["required"] = REQUIRED
            if isinstance(field, forms.EmailField):
                field.error_messages["invalid"] = EMAIL
                field.widget.attrs["autocomplete"] = "email"
        self.fields["website"].widget.attrs.update({"tabindex": "-1", "autocomplete": "off"})

    def grid_fields(self):
        return [self[name] for name in self.fields if name not in ("consent", "website")]

    def clean_website(self):
        if self.cleaned_data.get("website"):
            raise forms.ValidationError("This form could not be sent.")
        return ""

    @classmethod
    def initial_from(cls, params):
        return {}

    def create_entry(self, page):  # pragma: no cover - implemented by subclasses
        raise NotImplementedError

    def save(self, page=None):
        """Store the entry, then notify after the transaction commits."""
        with transaction.atomic():
            entry = self.create_entry(page)
            transaction.on_commit(lambda: notify(self.kind, entry))
        return entry


def notify(kind, entry):
    """Call the optional notifier. Failures are logged without message content."""
    path = getattr(settings, "CHURCH_FORM_NOTIFIER", "")
    if not path:
        return
    try:
        import_string(path)(kind, entry)
    except Exception:
        logger.exception("Form notification failed for %s entry %s", kind, entry.pk)


class ContactForm(CrossroadsForm):
    kind = "contact"
    title = "Send us a message"
    intro = "We’ll reply by email."
    submit_label = "Send message"
    success_title = "Message received"
    success_message = "Thank you for getting in touch. Your message is with the BICF team, and someone will reply by email."
    consent_text = "I agree that BICF may use my name and email address to reply to this message."
    widths = {"name": "half", "email": "half"}
    TOPICS = ["I’m planning to visit", MEET_TOPIC, "Kids and teens", "Something else"]

    name = forms.CharField(label="Your name", max_length=200, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="Email address", max_length=254)
    topic = forms.ChoiceField(label="What’s it about?", choices=[("", "Choose…")] + [(t, t) for t in TOPICS])
    message = forms.CharField(label="Message", max_length=5000, widget=forms.Textarea(attrs={"rows": 5}))

    field_order = ["name", "email", "topic", "message", "consent", "website"]

    @classmethod
    def initial_from(cls, params):
        return {"topic": MEET_TOPIC} if params.get("topic") == "meet" else {}

    def create_entry(self, page):
        from .models import ContactMessage

        d = self.cleaned_data
        return ContactMessage.objects.create(name=d["name"], email=d["email"], topic=d["topic"], message=d["message"], page=page)


class PrayerForm(CrossroadsForm):
    kind = "prayer"
    title = "Prayer box"
    intro = "If you have need of prayer, fill in this form and our team will be praying for you. Your name and email are optional."
    submit_label = "Send prayer request"
    success_title = "We’ll be praying"
    success_message = "Your request has reached BICF, and we will be praying for you."
    consent_text = "I agree that the people at BICF who look after prayer requests may read this. It will not be shared with anyone else."
    widths = {"name": "half", "email": "half"}

    request = forms.CharField(label="Your prayer request", max_length=5000, widget=forms.Textarea(attrs={"rows": 5}))
    name = forms.CharField(label="Name", max_length=200, required=False, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="Email", max_length=254, required=False, help_text="Only if you’d like us to get back to you.")

    field_order = ["request", "name", "email", "consent", "website"]

    def create_entry(self, page):
        from .models import PrayerRequest

        d = self.cleaned_data
        return PrayerRequest.objects.create(request=d["request"], name=d["name"], email=d["email"], page=page)


FORMS = {"contact": ContactForm, "prayer": PrayerForm}
