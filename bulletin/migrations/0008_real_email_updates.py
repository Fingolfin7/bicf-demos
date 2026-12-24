"""Email updates go to real, confirmed addresses. The owner's own choice moves over; the
simulated ones made by visitors have no address and are dropped."""
from django.db import migrations, models


def carry_over(apps, schema_editor):
    Preference = apps.get_model("bulletin", "EmailPreference")
    seen = set()
    for row in Preference.objects.select_related("owner").order_by("pk"):
        address = (row.owner.email if row.owner else "").strip().lower()
        if not address or address in seen:
            row.delete()
            continue
        seen.add(address)
        Preference.objects.filter(pk=row.pk).update(email=address)


def plain_samples(apps, schema_editor):
    """The sample sheets told people to use made-up details."""
    Event = apps.get_model("events", "Event")
    sentence = " Use fictional details and an @example.test email."
    for event in Event.objects.filter(is_sample=True, intro__contains=sentence):
        Event.objects.filter(pk=event.pk).update(intro=event.intro.replace(sentence, ""))
    Event.objects.filter(slug="sample-welcome-pack", privacy_purpose="to demonstrate a fictional welcome pack request") \
        .update(privacy_purpose="to try out the welcome pack form")


class Migration(migrations.Migration):
    dependencies = [("bulletin", "0007_editors_send_alerts"), ("events", "0005_notification_live")]
    operations = [
        migrations.AddField("announcement", "emails_sent", models.PositiveIntegerField(default=0, editable=False)),
        migrations.AddField("emailpreference", "email", models.EmailField(max_length=254, null=True)),
        migrations.RunPython(carry_over, migrations.RunPython.noop),
        migrations.RunPython(plain_samples, migrations.RunPython.noop),
        migrations.RemoveField("emailpreference", "owner"),
        migrations.AlterField("emailpreference", "email", models.EmailField(max_length=254, unique=True)),
    ]
