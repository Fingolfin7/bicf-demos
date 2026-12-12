from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

GROUPS = {
    # Organizers see attendee data; they do not edit site content.
    "Event organizers": [
        "view_attendees", "view_event", "view_slot",
        "view_registration", "change_registration",
        "view_notification", "change_notification",
    ],
    # Editors manage event details and slots but cannot see attendees.
    "Event editors": [
        "view_event", "add_event", "change_event",
        "view_slot", "add_slot", "change_slot", "delete_slot",
    ],
}


class Command(BaseCommand):
    help = "Create or update the Event organizers / Event editors groups (idempotent)."

    def handle(self, *args, **options):
        for name, codenames in GROUPS.items():
            group, _ = Group.objects.get_or_create(name=name)
            perms = Permission.objects.filter(content_type__app_label="events", codename__in=codenames)
            group.permissions.add(*perms)
            self.stdout.write(f"{name}: {perms.count()} permissions")
