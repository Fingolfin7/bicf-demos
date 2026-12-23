"""Give testers a form that actually requests address and size autofill."""
from datetime import timedelta

from django.conf import settings
from django.db import migrations
from django.utils import timezone


def preview(apps, schema_editor):
    if settings.HOST != "bicf-staging.onrender.com" and not settings.DEBUG:
        return
    Event = apps.get_model("events", "Event")
    if not Event.objects.filter(slug="sample-join-art-and-bible", is_sample=True).exists():
        return
    event, created = Event.objects.get_or_create(slug="sample-welcome-pack", defaults=dict(
        title="Request a welcome pack", standalone=True, is_sample=True, is_published=True,
        starts_at=(timezone.localtime() + timedelta(days=365)).replace(hour=18, minute=0, second=0, microsecond=0),
        privacy_purpose="to demonstrate a fictional welcome pack request",
        intro="Try autofill with a fictional address. Nothing will be mailed. Use an @example.test email.",
    ))
    if not created:
        return
    apps.get_model("events", "Slot").objects.create(event=event, label="Demo pack", capacity=100)
    Field = apps.get_model("events", "FormField")
    for position, label in enumerate(["Preferred name", "Street and house number", "Apartment or unit",
                                      "City", "Postcode", "Country", "T-shirt size"]):
        size = label == "T-shirt size"
        Field.objects.create(event=event, position=position, label=label, kind="select" if size else "text",
                             choices="XS\nS\nM\nL\nXL\nXXL" if size else "")


class Migration(migrations.Migration):
    dependencies = [("bulletin", "0003_announcement_email_delivery_emailpreference")]
    operations = [migrations.RunPython(preview, migrations.RunPython.noop)]
