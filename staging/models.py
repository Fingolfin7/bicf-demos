from django.db import models


class Upload(models.Model):
    """Small Wagtail uploads and derived images live in the backed-up database."""

    name = models.CharField(max_length=512, primary_key=True)
    data = models.BinaryField()
    created = models.DateTimeField(auto_now_add=True)


class Scheduler(models.Model):
    digest = models.CharField(max_length=64, unique=True)
    last_run = models.DateTimeField(null=True)

