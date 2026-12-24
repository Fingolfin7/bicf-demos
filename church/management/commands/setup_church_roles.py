"""Create the website roles. Safe to repeat; it only adds missing permissions.

* Editors        – edit, preview and publish pages, photos, weekly groups, menus and church details, and send phone alerts.
* Contact inbox  – read and delete contact form messages.
* Prayer team    – read and delete prayer requests.

Event organizer permissions belong to the events app.
"""

from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.db import transaction
from wagtail.models import Collection, GroupCollectionPermission, GroupPagePermission, Page

ROLE_MODEL_PERMS = {
    "Editors": [
        ("church", "add_group"), ("church", "change_group"), ("church", "delete_group"), ("church", "view_group"),
        ("church", "change_sitesettings"), ("church", "change_menusettings"),
        ("bulletin", "send_alerts"),
    ],
    "Contact inbox": [("church", "view_contactmessage"), ("church", "delete_contactmessage")],
    "Prayer team": [("church", "view_prayerrequest"), ("church", "delete_prayerrequest")],
}
PAGE_PERMS = ["add_page", "change_page", "publish_page", "lock_page", "unlock_page"]
COLLECTION_PERMS = [("wagtailimages", ["add_image", "change_image", "choose_image"]),
                    ("wagtaildocs", ["add_document", "change_document", "choose_document"])]


def perms(app_label, codenames):
    return list(Permission.objects.filter(content_type__app_label=app_label, codename__in=codenames))


class Command(BaseCommand):
    help = "Create the Editors, Contact inbox and Prayer team groups with their permissions."

    @transaction.atomic
    def handle(self, *args, **opts):
        admin_access = perms("wagtailadmin", ["access_admin"])
        for name, model_perms in ROLE_MODEL_PERMS.items():
            group, created = Group.objects.get_or_create(name=name)
            group.permissions.add(*admin_access)
            for app_label, codename in model_perms:
                group.permissions.add(*perms(app_label, [codename]))
            self.stdout.write(f"{'Created' if created else 'Updated'} group “{name}”")

        editors = Group.objects.get(name="Editors")
        root_page = Page.get_first_root_node()
        for perm in perms("wagtailcore", PAGE_PERMS):
            GroupPagePermission.objects.get_or_create(group=editors, page=root_page, permission=perm)
        root_collection = Collection.get_first_root_node()
        for app_label, codenames in COLLECTION_PERMS:
            for perm in perms(app_label, codenames):
                GroupCollectionPermission.objects.get_or_create(group=editors, collection=root_collection, permission=perm)
        self.stdout.write(self.style.SUCCESS("Roles are ready. Add people to them under Settings › Users."))
