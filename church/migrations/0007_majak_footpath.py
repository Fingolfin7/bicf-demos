"""Replace the original demo directions only. Preserve edits and StreamField IDs."""
from django.db import migrations


OLD = [
    {
        "step": "Get to the Haškova stop",
        "detail": "The stop to look up is Haškova, in Lesná. IDOS will show you the best connection from where you are."
    },
    {
        "step": "Walk up Majdalenky",
        "detail": "Take the path in front of the BILLA supermarket, heading north up Majdalenky."
    },
    {
        "step": "Keep straight on to Dusíkova",
        "detail": "Follow the path past the Infinit wellness centre until it meets Dusíkova. It's about a five-minute walk."
    },
    {
        "step": "Maják is on your left",
        "detail": "It's the yellow building at Dusíkova 5. If you're driving, there's a car park on Dusíkova."
    }
]
NEW = [
    {
        "step": "Get to the Haškova stop",
        "detail": "The stop to look up is Haškova, in Lesná. IDOS will show you the best connection from where you are."
    },
    {
        "step": "Find the path beside BILLA",
        "detail": "Start on the supermarket side of Okružní. Take the footpath away from the bus stops, keeping BILLA on your right."
    },
    {
        "step": "Stay on the footpath",
        "detail": "Continue straight past Majdalenky to Dusíkova. The walk from the stop is about 400 metres."
    },
    {
        "step": "Maják is on your left",
        "detail": "At Dusíkova, follow the short lane down to the yellow building at number 5. Turn left into the courtyard."
    }
]


def replace_directions(apps, schema_editor, before, after):
    settings = apps.get_model("church", "SiteSettings")
    for site in settings.objects.using(schema_editor.connection.alias).filter(address="Dusíkova 5, 638 00 Brno"):
        blocks = site.directions.get_prep_value()
        if [block["value"] for block in blocks] == before:
            for block, value in zip(blocks, after):
                block["value"] = value
            site.directions = blocks
            site.save(using=schema_editor.connection.alias, update_fields=["directions"])


def forwards(apps, schema_editor):
    replace_directions(apps, schema_editor, OLD, NEW)


def backwards(apps, schema_editor):
    replace_directions(apps, schema_editor, NEW, OLD)


class Migration(migrations.Migration):
    dependencies = [("church", "0006_homepage_highlight_mode_homepage_highlights")]
    operations = [migrations.RunPython(forwards, backwards)]
