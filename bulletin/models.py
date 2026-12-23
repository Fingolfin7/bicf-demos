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
    published = models.DateTimeField(auto_now_add=True)
    delivery = models.CharField(max_length=120, default="In app only", editable=False)
    email_delivery = models.CharField(max_length=120, default="Off", editable=False)

    class Meta:
        ordering = ["-published", "-pk"]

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
    # A guest preview is scoped to a browser session. Only an authenticated,
    # verified owner can ever obtain a preference with a real recipient.
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True)
    news = models.BooleanField(default=False)
    events = models.BooleanField(default=False)
    newsletters = models.BooleanField(default=False)
    updated = models.DateTimeField(auto_now=True)
