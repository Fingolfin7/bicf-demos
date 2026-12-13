from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group as AuthGroup
from django.core.management import call_command
from django.test import TestCase
from wagtail.models import GroupPagePermission

from church.blocks import ContentStreamBlock, HomeStreamBlock
from church.models import ContactMessage, PrayerRequest

from .utils import make_site_tree


class RolesTests(TestCase):
    def setUp(self):
        make_site_tree()
        call_command("setup_church_roles", stdout=StringIO())
        call_command("setup_church_roles", stdout=StringIO())  # repeatable
        ContactMessage.objects.create(name="Ana", email="ana@example.com", topic="Something else", message="Hi")
        PrayerRequest.objects.create(request="Please pray")

    def user_in(self, group_name):
        user = get_user_model().objects.create_user(username=group_name.replace(" ", ""))
        self.assertFalse(user.has_usable_password())
        user.groups.add(AuthGroup.objects.get(name=group_name))
        self.client.force_login(user)
        return user

    def test_groups_created_once(self):
        self.assertEqual(AuthGroup.objects.filter(name__in=["Editors", "Contact inbox", "Prayer team"]).count(), 3)
        editors = AuthGroup.objects.get(name="Editors")
        self.assertTrue(GroupPagePermission.objects.filter(group=editors, permission__codename="publish_page").exists())
        self.assertEqual(GroupPagePermission.objects.filter(group=editors, permission__codename="publish_page").count(), 1)

    def test_prayer_requests_only_for_prayer_team(self):
        user = self.user_in("Contact inbox")
        self.assertTrue(user.has_perm("church.view_contactmessage"))
        self.assertFalse(user.has_perm("church.view_prayerrequest"))
        prayer = get_user_model().objects.create_user(username="pray")
        self.assertFalse(prayer.has_usable_password())
        prayer.groups.add(AuthGroup.objects.get(name="Prayer team"))
        self.assertTrue(prayer.has_perm("church.view_prayerrequest"))
        self.assertFalse(prayer.has_perm("church.view_contactmessage"))

    def test_editors_cannot_read_messages(self):
        editor = get_user_model().objects.create_user(username="ed")
        self.assertFalse(editor.has_usable_password())
        editor.groups.add(AuthGroup.objects.get(name="Editors"))
        self.assertTrue(editor.has_perm("wagtailadmin.access_admin"))
        self.assertTrue(editor.has_perm("church.change_menusettings"))
        self.assertFalse(editor.has_perm("church.view_prayerrequest"))
        self.assertFalse(editor.has_perm("church.view_contactmessage"))


class BlockDefinitionTests(TestCase):
    def test_every_block_has_a_preview_description(self):
        for stream_block in (HomeStreamBlock(), ContentStreamBlock()):
            for name, block in stream_block.child_blocks.items():
                with self.subTest(block=name):
                    self.assertTrue(block.meta.description)

    def test_home_allows_one_hero(self):
        self.assertEqual(HomeStreamBlock().meta.block_counts["hero"]["max_num"], 1)
