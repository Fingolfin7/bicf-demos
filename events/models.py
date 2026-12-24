"""Event registration data.

Organizer data (registrations, notifications) lives only in these tables and is
never exposed through public pages, JSON or logs.
"""

import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .conf import local_tz


class Event(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        CANCELED = "canceled", "Canceled"

    # Fields whose change triggers an "event changed" notice to attendees.
    MATERIAL_FIELDS = ("starts_at", "ends_at", "all_day", "time_note", "location")

    slug = models.SlugField(
        max_length=100,
        unique=True,
        help_text="Used in the signup address /signup/<slug>/. Do not change once shared.",
    )
    title = models.CharField(max_length=200)
    summary = models.TextField(blank=True)
    intro = models.TextField(blank=True, help_text="Shown above the signup form.")
    description = models.TextField(blank=True)
    location = models.CharField(max_length=200, blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    all_day = models.BooleanField(
        default=False, help_text="No specific start time; calendars show the whole day."
    )
    time_note = models.CharField(
        max_length=100, blank=True, help_text='Optional wording such as "after the service".'
    )
    registration_closes_at = models.DateTimeField(
        null=True, blank=True, help_text="Defaults to the event start if empty."
    )
    image = models.CharField(max_length=300, blank=True, help_text="Image path or URL.")
    is_published = models.BooleanField(default=True)
    standalone = models.BooleanField(default=False, help_text="Use the start time as a signup deadline only.")
    is_template = models.BooleanField(default=False)
    sensitive = models.BooleanField(default=False, verbose_name="Restricted attendee list",
        help_text="Only assigned organizers and superusers can see responses.")
    privacy_purpose = models.CharField(max_length=280, blank=True,
        help_text="Explain why you need the answers in plain language. Visible to visitors.")
    retention_days = models.PositiveSmallIntegerField(null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(3650)],
        help_text="Optional staging override in days after the event ends or the form closes. Shortening this may delete existing responses at the next cleanup.")
    organizers = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="assigned_sheets",
        help_text="For restricted sheets, blank means superusers only. Otherwise blank allows all organizers. Selecting organizers limits access to them and superusers.",
    )
    is_sample = models.BooleanField(
        default=False, help_text="Sample/test event. Shown with a clear sample label."
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    change_version = models.PositiveIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at", "id"]
        permissions = [("view_attendees", "Can view attendee lists and exports")]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("events:signup", args=[self.slug])

    @property
    def is_canceled(self):
        return self.status == self.Status.CANCELED

    @property
    def effective_ends_at(self):
        if self.ends_at:
            return self.ends_at
        if self.all_day:
            local = self.starts_at.astimezone(local_tz())
            return local.replace(hour=23, minute=59, second=0, microsecond=0)
        return self.starts_at + timedelta(hours=2)

    @property
    def closes_at(self):
        return min(self.registration_closes_at or self.starts_at, self.starts_at)

    def registration_open(self, now=None):
        now = now or timezone.now()
        return self.is_published and not self.is_template and not self.is_canceled and now < self.closes_at

    @property
    def local_starts_at(self):
        return self.starts_at.astimezone(local_tz())

    @property
    def local_ends_at(self):
        return self.ends_at.astimezone(local_tz()) if self.ends_at else None

    @property
    def time_label(self):
        """The time as shown beside the date on the website and in the app."""
        if self.time_note:
            return self.time_note
        start, end = self.local_starts_at, self.local_ends_at
        several_days = end and end.date() != start.date()
        if self.all_day:
            return f"{start:%A} to {end:%A}" if several_days else "All day"
        if several_days:
            return f"{start:%A %H:%M} to {end:%A %H:%M}"
        return f"{start:%H:%M}–{end:%H:%M}" if end else f"{start:%H:%M}"


class Slot(models.Model):
    """A choice within an event. ``key`` is stable so renaming/reordering keeps signups."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="slots")
    key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    label = models.CharField(max_length=200)
    note = models.CharField(max_length=200, blank=True)
    capacity = models.PositiveIntegerField()
    waitlist_enabled = models.BooleanField(default=True)
    is_active = models.BooleanField(
        default=True, help_text="Untick to hide a slot that already has signups."
    )
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.event} – {self.label}"


class FormField(models.Model):
    class Kind(models.TextChoices):
        TEXT = "text", "Short text"
        TEXTAREA = "textarea", "Long text"
        SELECT = "select", "Dropdown"
        CHECKBOX = "checkbox", "Checkbox"
        DATE = "date", "Date"
        NUMBER = "number", "Number"

    event = models.ForeignKey(Event, related_name="questions", on_delete=models.CASCADE)
    key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    label = models.CharField(max_length=160)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.TEXT)
    choices = models.TextField(blank=True, max_length=4000, help_text="For dropdowns, enter one choice per line.")
    help_text = models.CharField(max_length=250, blank=True)
    required = models.BooleanField(default=False)
    position = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["position", "pk"]

    @property
    def options(self):
        return [s.strip() for s in self.choices.splitlines() if s.strip()]

    def clean(self):
        if self.kind == self.Kind.SELECT:
            options = self.options
            if not 1 <= len(options) <= 100 or len(set(options)) != len(options) or any(len(s) > 160 for s in options):
                raise ValidationError({"choices": "Add 1 to 100 distinct choices of up to 160 characters, one per line."})

    def __str__(self):
        return self.label


class Registration(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        WAITLISTED = "waitlisted", "Waitlisted"
        OFFERED = "offered", "Place offered"
        CANCELED = "canceled", "Canceled"
        EXPIRED = "expired", "Offer expired"

    # Statuses that occupy a place.
    HOLDING = (Status.CONFIRMED, Status.OFFERED)
    # Statuses still interested in the event.
    ACTIVE = (Status.CONFIRMED, Status.OFFERED, Status.WAITLISTED)

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="registrations")
    slot = models.ForeignKey(Slot, on_delete=models.PROTECT, related_name="registrations")
    name = models.CharField(max_length=200)
    email = models.EmailField(max_length=254)
    phone = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    consent = models.BooleanField(default=False)
    consent_at = models.DateTimeField(null=True, blank=True)
    consent_wording = models.TextField(blank=True, editable=False)
    notice_version = models.CharField(max_length=128, blank=True, editable=False)
    notice_text = models.TextField(blank=True, editable=False)
    status = models.CharField(max_length=20, choices=Status.choices)
    submission_key = models.UUIDField(unique=True, editable=False)
    inbox_test = models.BooleanField(default=False, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    offered_at = models.DateTimeField(null=True, blank=True)
    offer_expires_at = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["slot", "email"],
                condition=Q(status__in=["confirmed", "offered", "waitlisted"]),
                name="events_unique_active_email_per_slot",
            )
        ]
        indexes = [models.Index(fields=["slot", "status", "created_at"])]

    def __str__(self):
        return f"Registration {self.public_id} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        if self.slot_id and not self.event_id:
            self.event_id = self.slot.event_id
        super().save(*args, **kwargs)

    @property
    def is_active(self):
        return self.status in self.ACTIVE


class Answer(models.Model):
    """Keep the original question even if its definition is renamed or removed."""
    registration = models.ForeignKey(Registration, related_name="answers", on_delete=models.CASCADE)
    field_key = models.UUIDField()
    label = models.CharField(max_length=160)
    kind = models.CharField(max_length=16)
    value = models.TextField(blank=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["registration", "field_key"], name="one_answer_per_question")
        ]


class Notification(models.Model):
    """Transactional outbox row. Content is rendered at send time from current data."""

    class Kind(models.TextChoices):
        CONFIRMATION = "confirmation", "Registration confirmed"
        WAITLISTED = "waitlisted", "Added to waitlist"
        OFFER = "offer", "Place offered"
        OFFER_EXPIRED = "offer_expired", "Offer expired"
        CANCELLATION = "cancellation", "Cancellation confirmed"
        REMINDER = "reminder", "Reminder"
        EVENT_CHANGED = "event_changed", "Event changed"
        EVENT_CANCELED = "event_canceled", "Event canceled"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="notifications")
    registration = models.ForeignKey(
        Registration,
        on_delete=models.CASCADE,
        related_name="notifications",
        null=True,
        blank=True,
    )
    kind = models.CharField(max_length=30, choices=Kind.choices)
    to_email = models.EmailField(max_length=254)
    dedup_key = models.CharField(max_length=200, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    locked_until = models.DateTimeField(null=True, blank=True)
    live = models.BooleanField(default=False, editable=False, help_text="Sent to a real inbox, not simulated.")
    sent_at = models.DateTimeField(null=True, blank=True)
    provider_message_id = models.CharField(max_length=200, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        return f"{self.get_kind_display()} ({self.get_status_display()})"
