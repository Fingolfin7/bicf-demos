import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Sunday(models.Model):
    date = models.DateField(unique=True, help_text="Sunday in Brno")
    topic = models.CharField(max_length=100)
    speaker = models.CharField(max_length=100, blank=True)
    notes = models.TextField(max_length=500, blank=True)
    sample = models.BooleanField(default=False)

    def clean(self):
        if self.date and self.date.weekday() != 6:
            raise ValidationError({"date": "Choose a Sunday."})

    def __str__(self):
        return f"{self.date} · {self.topic}"


class GroupSignup(models.Model):
    group = models.OneToOneField("church.Group", on_delete=models.CASCADE)
    sheet = models.ForeignKey("events.Event", on_delete=models.CASCADE, limit_choices_to={"is_template": False})

    def __str__(self):
        return f"{self.group} · {self.sheet}"


class Announcement(models.Model):
    title = models.CharField(max_length=80)
    message = models.TextField(max_length=240)
    reading = models.ForeignKey("wagtailcore.Page", blank=True, null=True, on_delete=models.SET_NULL,
                                verbose_name="Article or newsletter")
    event = models.ForeignKey("events.Event", blank=True, null=True, on_delete=models.SET_NULL,
                              limit_choices_to={"is_template": False, "is_published": True, "status": "scheduled"})
    event_page = models.ForeignKey("church.EventPage", blank=True, null=True, on_delete=models.SET_NULL,
                                   related_name="+", editable=False)
    published = models.DateTimeField(auto_now_add=True)
    delivery = models.CharField(max_length=120, default="In app only", editable=False)
    email_delivery = models.CharField(max_length=120, default="Off", editable=False)
    emails_sent = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["-published", "-pk"]

    def __str__(self):
        return self.title


class ScheduledAlert(models.Model):
    """An announcement waiting to go out, once or again and again. See bulletin.alerts for the rules."""

    class Repeat(models.TextChoices):
        NEVER = "", "Just once"
        WEEKLY = "week", "Every week"
        FORTNIGHTLY = "fortnight", "Every two weeks"
        MONTHLY = "month", "Every month, same weekday (e.g. first Friday)"

    title = models.CharField(max_length=80)
    message = models.TextField(max_length=240, blank=True)
    event = models.ForeignKey("events.Event", blank=True, null=True, on_delete=models.CASCADE, related_name="alerts")
    event_page = models.ForeignKey("church.EventPage", blank=True, null=True, on_delete=models.CASCADE,
                                   related_name="alerts")
    reading = models.ForeignKey("wagtailcore.Page", blank=True, null=True, on_delete=models.CASCADE, related_name="+")
    phone = models.BooleanField(default=True)
    email = models.BooleanField(default=False)
    # Either a first date and time, or a number of days before the linked event.
    first_at = models.DateTimeField(null=True, blank=True)
    repeat = models.CharField(max_length=10, choices=Repeat.choices, blank=True, default="")
    repeat_until = models.DateField(null=True, blank=True)
    days_before = models.PositiveSmallIntegerField(null=True, blank=True)
    at_time = models.TimeField(null=True, blank=True)
    next_at = models.DateTimeField(null=True, blank=True, db_index=True, editable=False)
    paused = models.BooleanField(default=False)
    last_sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    note = models.CharField(max_length=200, blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["next_at", "pk"]
        permissions = [("send_alerts", "Can send and schedule phone alerts")]

    def __str__(self):
        return self.title


# No admin views for private keys or device addresses.
class PushKey(models.Model):
    encrypted = models.BinaryField()


class Device(models.Model):
    endpoint = models.URLField(unique=True, max_length=1500)
    keys = models.JSONField()
    updated = models.DateTimeField(auto_now=True)


class EmailPreference(models.Model):
    """Someone who asked for updates by email and proved the address is theirs (bulletin.mail)."""

    email = models.EmailField(max_length=254, unique=True)
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    news = models.BooleanField(default=False)
    events = models.BooleanField(default=False)
    newsletters = models.BooleanField(default=False)
    updated = models.DateTimeField(auto_now=True)
