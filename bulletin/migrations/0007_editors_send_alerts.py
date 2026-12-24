"""Let the existing Editors send and schedule alerts. New sites get this from setup_church_roles."""
from django.db import migrations


def allow(apps, schema_editor):
    editors = apps.get_model("auth", "Group").objects.filter(name="Editors").first()
    if editors is None:
        return
    # Permissions are normally created after all migrations have run, so make this one now.
    kind, _ = apps.get_model("contenttypes", "ContentType").objects.get_or_create(
        app_label="bulletin", model="scheduledalert")
    permission, _ = apps.get_model("auth", "Permission").objects.get_or_create(
        content_type=kind, codename="send_alerts", defaults={"name": "Can send and schedule phone alerts"})
    editors.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("bulletin", "0006_scheduled_alerts"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]
    operations = [migrations.RunPython(allow, migrations.RunPython.noop)]
