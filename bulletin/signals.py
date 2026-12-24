"""Forget the remembered newest announcement (bulletin.views.latest) when it may have changed."""
from uuid import uuid4

from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from wagtail.models import PageViewRestriction
from wagtail.signals import page_published, page_unpublished

from .models import Announcement


def _forget():
    # A new version rather than a delete: an answer worked out just before this can't be stored as current.
    cache.set("latest:version", uuid4().hex, None)


@receiver([post_save, post_delete], sender=Announcement)
@receiver([post_save, post_delete], sender=PageViewRestriction)
@receiver([page_published, page_unpublished])
def announcements_changed(sender, **kwargs):
    _forget()
    transaction.on_commit(_forget)
