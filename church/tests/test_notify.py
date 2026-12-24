from unittest.mock import Mock, patch

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings

from church import notify
from church.importer import body_stream
from church.models import ContactMessage, PrayerRequest, StandardPage

from .test_forms import VALID_CONTACT
from .utils import make_site_tree, publish


@override_settings(STAGING=True, EVENTS_LIVE_EMAIL=True, BREVO_API_KEY="mock", BREVO_SENDER_EMAIL="sender@church-member.cz",
                   EVENTS_EMAIL_BACKEND=None, SITE_URL="https://bicf-staging.onrender.com", CHURCH_CLOSED_FORMS={"prayer"})
class TestSiteFormTests(TestCase):
    def setUp(self):
        make_site_tree()
        cache.clear()
        self.addCleanup(cache.clear)
        http = patch("events.notifications.requests.post")
        self.post = http.start()
        self.addCleanup(http.stop)
        self.post.return_value = Mock(status_code=201, json=lambda: {"messageId": "mock"})

    def test_visitor_message_arrives_and_the_inbox_team_is_told_without_its_content(self):
        User.objects.create_superuser("root", "root@church-member.cz")
        helper = User.objects.create_user("helper", "helper@church-member.cz")
        helper.groups.add(Group.objects.get_or_create(name="Contact inbox")[0])
        with patch("bulletin.mail.executor.submit", side_effect=lambda job, *args: job(*args)), \
                patch("church.notify.connections.close_all"), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/contact/", VALID_CONTACT)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ContactMessage.objects.get().name, "Ana")
        self.post.assert_called_once()
        data = self.post.call_args.kwargs["json"]
        self.assertEqual(data["to"], [{"email": "helper@church-member.cz"}])
        for private in ("Ana", "ana@example.com", "Hello!"):
            self.assertNotIn(private, str(data))
        self.assertIn("/admin/", data["textContent"])

    def test_administrators_are_told_when_nobody_has_the_inbox(self):
        User.objects.create_superuser("root", "root@church-member.cz")
        User.objects.create_superuser("gone", "gone@church-member.cz", is_active=False)
        self.assertEqual(notify.readers("contact"), ["root@church-member.cz"])

    @override_settings(CHURCH_CLOSED_FORMS=set())
    def test_prayer_request_notice_goes_to_the_owner_without_its_words(self):
        User.objects.create_superuser("root", "root@church-member.cz")
        helper = User.objects.create_user("helper", "helper@church-member.cz")
        helper.groups.add(Group.objects.get_or_create(name="Contact inbox")[0])
        with patch("bulletin.mail.executor.submit", side_effect=lambda job, *args: job(*args)), \
                patch("church.notify.connections.close_all"), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/prayer-box/", {"request": "For my exams", "name": "Ana", "consent": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PrayerRequest.objects.get().request, "For my exams")
        data = self.post.call_args.kwargs["json"]
        self.assertEqual((self.post.call_count, data["to"]), (1, [{"email": "root@church-member.cz"}]))
        self.assertNotIn("exams", str(data))
        self.assertNotIn("Ana", str(data))

    def test_prayer_box_can_be_closed(self):
        page = self.client.get("/prayer-box/")
        self.assertContains(page, "Not open yet")
        self.assertNotContains(page, "<textarea")
        self.assertEqual(self.client.post("/prayer-box/", {"request": "x", "consent": "on"}).status_code, 405)
        self.assertFalse(PrayerRequest.objects.exists())
        with self.settings(CHURCH_CLOSED_FORMS=set()):
            self.assertContains(self.client.get("/prayer-box/"), "Send prayer request")

    def test_flood_is_stopped(self):
        codes = [self.client.post("/contact/", {}).status_code for _ in range(21)]
        self.assertEqual((codes[0], codes[-1]), (200, 429))


class PrivacyPageTests(TestCase):
    def setUp(self):
        self.page = StandardPage(title="Privacy", slug="privacy", body=body_stream("Use an address ending in @example.test."))
        make_site_tree()["home"].add_child(instance=self.page)

    def run_it(self):
        call_command("update_privacy_page", stdout=Mock())
        return str(StandardPage.objects.get(pk=self.page.pk).body.raw_data)

    def test_old_instructions_are_replaced_once(self):
        publish(self.page)
        self.assertNotIn("example.test", self.run_it())
        self.assertIn("Brevo", self.run_it())
        self.assertEqual(self.page.revisions.count(), 2)

    def test_an_edited_page_is_left_alone(self):
        self.page.body = body_stream("Our own words.")
        publish(self.page)
        self.assertIn("Our own words.", self.run_it())
