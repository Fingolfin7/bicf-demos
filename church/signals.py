"""Keep event pages in step with their signup sheet, however the sheet was changed."""
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from wagtail.signals import page_published


@receiver(post_save, sender="events.Event")
def update_event_pages(sender, instance, created, raw=False, **kwargs):
    if raw or created:
        return
    from .models import EventPage

    for page in EventPage.objects.filter(signup_slug=instance.slug):
        page.sheet = instance
        moved = page.follow_sheet()
        if moved:
            page.save(update_fields=moved)
        # Patch the saved drafts too, or publishing one later would bring the old date back.
        for revision in {page.latest_revision, page.live_revision} - {None}:
            if revision.content.get("signup_slug") != instance.slug:
                continue
            changes = {"date": page.date.isoformat(), "time": page.time, "location": page.location}
            if any(revision.content.get(name) != value for name, value in changes.items()):
                revision.content.update(changes)
                revision.save(update_fields=["content"])


@receiver(page_published)
@receiver(post_save, sender="events.Event")
def check_reminders(sender, **kwargs):
    """A moved event moves its reminders, so work out again when the next one is due."""
    from bulletin import ticker

    transaction.on_commit(ticker.nudge)
