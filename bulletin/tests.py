from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from django.utils.formats import date_format
from requests import Response

from church.models import Group
from church.tests.utils import make_site_tree
from events.models import FormField
from events.tests.test_custom_forms import base_data
from events.tests.helpers import make_event

from . import push
from .models import Announcement, Device, GroupSignup, Sunday


@override_settings(STAGING=True)
class AppTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_site_tree()

    def test_schedule_and_links(self):
        today = timezone.localdate()
        day = today + timedelta(days=6 - today.weekday())
        Sunday.objects.create(date=day, speaker="Taylor", topic="Light")
        event, _ = make_event("christmas-volunteers", title="Duplicate sheet")
        make_event("private", is_published=False, title="Private event")
        make_event("canceled", status="canceled", title="Canceled event")
        make_event("template", is_template=True, title="Private template")
        standalone, _ = make_event("meetup", standalone=True, title="Our group")
        GroupSignup.objects.create(group=Group.objects.get(slug="young-adults"), sheet=standalone)
        home = self.client.get("/app/")
        self.assertContains(home, "Taylor")
        self.assertContains(home, "<h3>Carols by candlelight</h3>", count=1)
        self.assertContains(home, "<b>Carols by candlelight</b>", count=1)
        self.assertContains(home, event.get_absolute_url())
        self.assertContains(home, "Closes " + date_format(timezone.localtime(standalone.closes_at), "j M Y"))
        for hidden in ["Duplicate sheet", "Private event", "Canceled event", "Private template", "Old picnic"]:
            self.assertNotContains(home, hidden)
        self.assertContains(self.client.get("/app/groups/"), standalone.get_absolute_url())
        calendar = self.client.get(f"/app/calendar/?month={day:%Y-%m}")
        self.assertContains(calendar, "Taylor")
        self.assertNotContains(calendar, "Our group")
        self.assertEqual(self.client.get("/app/calendar/?month=9999-12").status_code, 200)
        self.assertNotContains(self.client.get("/"), "Speaking · Taylor")

    def test_staff_publish_explicit_opt_in(self):
        url = "/staff/bulletin/announcement/add/"
        post = {"title": "Room change", "message": "Meet upstairs"}
        self.assertRedirects(self.client.post(url, post), "/review/?next=" + url, fetch_redirect_response=False)
        user = get_user_model().objects.create_user("editor", is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.post(url, post).status_code, 403)
        user.is_superuser = True
        user.save()
        self.assertContains(self.client.get("/staff/"), "Publish an announcement")
        self.client.post(url, post)
        self.assertFalse(Announcement.objects.exists())
        with patch.object(push.executor, "submit") as submit:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.post(url, {**post, "confirm": "on"}).status_code, 302)
            submit.assert_not_called()
            with self.captureOnCommitCallbacks(execute=True):
                result = self.client.post(url, {**post, "confirm": "on", "alert": "on"})
                self.assertEqual(result.status_code, 302)
            notice = Announcement.objects.first()
            submit.assert_called_once_with(push.broadcast, notice.pk)
        self.assertContains(self.client.get(f"/staff/bulletin/announcement/{notice.pk}/change/"), notice.title)
        self.client.logout()
        self.assertContains(self.client.get("/app/updates/"), notice.message)
        self.assertEqual(self.client.get("/app/latest/").json(), {"id": notice.pk})

    def test_remembered_notice_matches_wording_and_questions_but_cannot_grant_consent(self):
        first, slot = make_event("first")
        second, _ = make_event("second")
        for event in (first, second):
            FormField.objects.create(event=event, kind="text", label="Street address")
        def key(event):
            return self.client.get(event.get_absolute_url()).context["review_key"]

        original = key(first)
        self.assertTrue(original)
        self.assertEqual(original, key(second))
        post = base_data(str(slot.key), first, consent="")
        post["review_key"] = original
        response = self.client.post(first.get_absolute_url(), post)
        self.assertIn("consent", response.context["form"].errors)
        self.assertNotContains(response, "data-autofill", status_code=400)
        post["consent"] = "on"
        receipt = self.client.post(first.get_absolute_url(), post)
        self.assertEqual(receipt.status_code, 302)
        self.assertContains(self.client.get(receipt.url), f'data-reviewed="{original}"')
        self.assertNotContains(Client().get(receipt.url), "data-reviewed")
        second.questions.update(label="Full address")
        self.assertNotEqual(original, key(second))
        second.questions.update(label="Street address")
        second.privacy_purpose = "to send the welcome pack"
        second.save()
        self.assertNotEqual(original, key(second))
        second.sensitive = True
        second.save()
        self.assertEqual(key(second), "")


@override_settings(STAGING=True, HOST="bicf-staging.onrender.com")
class PushTests(TestCase):
    def setUp(self):
        cache.clear()
        self.url = "/app/device/"
        self.sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc:xyz",
                    "keys": {"auth": "AAAAAAAAAAAAAAAAAAAAAA", "p256dh": push.public_key()},
                    "action": "subscribe"}

    def test_device(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url, self.sub, content_type="application/json").status_code, 403)
        for endpoint in ("https://localhost/a", "https://push.apple.com@localhost/a",
                         "http://push.apple.com/test", "https://push.apple.com.evil.example/a"):
            self.assertEqual(self.client.post(self.url, {**self.sub, "endpoint": endpoint},
                                              content_type="application/json").status_code, 400)
        for _ in range(2):
            self.assertEqual(self.client.post(self.url, self.sub, content_type="application/json").status_code, 204)
        self.assertEqual(Device.objects.count(), 1)
        self.sub["action"] = "status"
        self.assertTrue(self.client.post(self.url, self.sub, content_type="application/json").json()["active"])
        self.sub["action"] = "unsubscribe"
        self.assertEqual(self.client.post(self.url, self.sub, content_type="application/json").status_code, 204)
        self.assertFalse(Device.objects.exists())

    @patch("bulletin.push.connections.close_all")
    @patch("requests.Session.post")
    def test_real_signing_encryption_expiry_and_no_redirects(self, send, close):
        self.assertEqual(push.public_key(), self.sub["keys"]["p256dh"])
        for suffix in ("one", "two", "three"):
            Device.objects.create(endpoint=self.sub["endpoint"] + suffix, keys=self.sub["keys"])
        responses = []
        for code in (201, 410, 503):
            response = Response()
            response.status_code = code
            response._content = b""
            responses.append(response)
        send.side_effect = responses
        notice = Announcement.objects.create(title="Sunday", message="Demo announcement")
        push.broadcast(notice.pk)
        notice.refresh_from_db()
        self.assertEqual(notice.delivery, "1 accepted, 1 failed, 1 expired")
        self.assertEqual(Device.objects.count(), 2)
        for call in send.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertIn("Authorization", call.kwargs["headers"])
            self.assertNotIn(b"Demo announcement", call.kwargs["data"])
