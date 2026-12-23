"""One-time examples on the dedicated demo only. Never repopulate deleted samples."""
from datetime import timedelta

from django.conf import settings
from django.db import migrations
from django.utils import timezone


def preview(apps, schema_editor):
    if settings.HOST != "bicf-staging.onrender.com" and not settings.DEBUG:
        return
    Group = apps.get_model("church", "Group")
    Event = apps.get_model("events", "Event")
    Slot = apps.get_model("events", "Slot")
    GroupSignup = apps.get_model("bulletin", "GroupSignup")
    Sunday = apps.get_model("bulletin", "Sunday")
    if not Group.objects.exists():
        return
    now = timezone.localtime()
    for week in range(2):
        Sunday.objects.get_or_create(
            date=now.date() + timedelta(days=6 - now.weekday(), weeks=week),
            defaults=dict(topic=("A light in the darkness", "A new beginning")[week],
                          speaker=("Alex Morgan", "Sam Parker")[week], sample=True),
        )
    for slug in ("young-adults", "art-and-bible"):
        group = Group.objects.filter(slug=slug).first()
        if not group:
            continue
        sheet, created = Event.objects.get_or_create(slug="sample-join-" + slug, defaults=dict(
            title=f"Join {group.name}", standalone=True, is_sample=True, is_published=True,
            starts_at=(now + timedelta(days=365)).replace(hour=18, minute=0, second=0, microsecond=0),
            intro="Practice signing up for a regular group. Use fictional details and an @example.test email.",
        ))
        if created:
            Slot.objects.create(event=sheet, label="I’d like to come along", capacity=100)
            GroupSignup.objects.create(group=group, sheet=sheet)


class Migration(migrations.Migration):
    dependencies = [("bulletin", "0001_initial")]
    operations = [migrations.RunPython(preview, migrations.RunPython.noop)]
