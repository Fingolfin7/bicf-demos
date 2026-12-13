from django.conf import settings
from django.db import models
from django.utils.crypto import salted_hmac


class Upload(models.Model):
    """Small Wagtail uploads and derived images live in the backed-up database."""

    name = models.CharField(max_length=512, primary_key=True)
    data = models.BinaryField()
    created = models.DateTimeField(auto_now_add=True)


class Scheduler(models.Model):
    digest = models.CharField(max_length=64, unique=True)
    last_run = models.DateTimeField(null=True)


class PrivacyLog(models.Model):
    """Keep only the operator, time and counts, never the subject of a request."""
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=32)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    counts = models.JSONField(default=dict)


class PendingRequest(models.Model):
    """An inactive account created at /request-access/, waiting for a superuser to approve it."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pending_request")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "account request"

    def __str__(self):
        return self.user.email

    @property
    def reference(self):
        # A non-sequential label to match in person. Never used to authenticate.
        return salted_hmac("bicf.request", f"{self.pk}:{self.user_id}").hexdigest()[:8].upper()

