import re
from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from events import inbox, notifications
from events.models import Notification
from events.tests.helpers import make_event, signup
from . import mail
from .models import Announcement, EmailPreference

ME = "ana@church-member.cz"
PATH = "/app/details/"
LIVE = dict(STAGING=True, HOST=inbox.TEST_HOST, SITE_URL="https://" + inbox.TEST_HOST, EVENTS_LIVE_EMAIL=True,
            BICF_TEST_RECIPIENT="", BREVO_SENDER_EMAIL="sender@church-member.cz", BREVO_API_KEY="mock",
            EVENTS_EMAIL_BACKEND=None, EVENTS_SEND_ON_COMMIT=False)


@override_settings(**LIVE)
class EmailUpdateTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        http = patch("events.notifications.requests.post")
        self.post = http.start()
        self.addCleanup(http.stop)
        self.post.return_value = Mock(status_code=201, json=lambda: {"messageId": "mock"})

    def sent(self):
        return [call.kwargs["json"] for call in self.post.call_args_list]

    def ask(self, email=ME, client=None, **ticks):
        return (client or self.client).post(PATH, {"email": email, **(ticks or {"news": "on"})}, follow=True)

    def link(self):
        return re.search(r"https://bicf-staging.onrender.com(/app/confirm/\S+)", self.sent()[-1]["textContent"])[1]

    def person(self, email=ME, **kinds):
        preference = mail.subscribe(email, kinds or {"news": True})
        EmailPreference.objects.update(updated=timezone.now() - timedelta(minutes=5))
        return preference

    def publish(self, event=None):
        notice = Announcement.objects.create(title="News", message="Hello <b>all</b>", event=event)
        return notice, mail.deliver(notice)

    def test_page_takes_real_details(self):
        page = self.client.get(PATH)
        for word in ("example.test", "fictional", "demo", "simulat"):
            self.assertNotContains(page, word)
        self.assertContains(page, "Email me the link")

    def test_nothing_is_stored_until_the_address_is_confirmed(self):
        self.assertContains(self.ask(" Ana@Church-Member.cz ", news="on", newsletters="on"), "Open the link we just emailed you")
        self.assertFalse(EmailPreference.objects.exists())
        data = self.sent()[0]
        self.assertEqual(data["to"], [{"email": ME}])
        self.assertNotIn("X-Sib-Sandbox", data["headers"])
        path = self.link()
        self.assertNotIn("ana", path.lower().split("/confirm/")[0])
        phone = Client()  # opened somewhere else; a mail scanner that only looks changes nothing
        self.assertContains(phone.get(path), ME)
        self.assertFalse(EmailPreference.objects.exists())
        self.assertContains(phone.post(path, follow=True), "Your email updates are on")
        preference = EmailPreference.objects.get()
        self.assertEqual((preference.email, preference.news, preference.events, preference.newsletters), (ME, True, False, True))

    def test_confirmed_browser_changes_and_stops_without_another_email(self):
        self.ask()
        self.client.post(self.link())
        self.ask(events="on")
        preference = EmailPreference.objects.get()
        self.assertEqual((preference.news, preference.events), (False, True))
        self.client.post(PATH, {"email": ME})
        self.assertFalse(EmailPreference.objects.exists())
        self.assertEqual(len(self.sent()), 1)

    def test_nobody_else_can_change_or_discover_a_subscription(self):
        self.person()
        stranger = Client()
        known, unknown = self.ask(client=stranger, events="on"), self.ask("new@church-member.cz", client=stranger, events="on")
        self.assertEqual(known.context["saved"], unknown.context["saved"])
        self.assertTrue(EmailPreference.objects.get().news)
        self.assertNotContains(Client().get(PATH), ME)

    def test_bad_input_limits_and_csrf(self):
        self.assertContains(self.ask("nope"), "Enter an email address")
        self.assertContains(self.client.post(PATH, {"email": ME}), "Tick at least one")
        self.assertContains(self.ask("x@example.com"), "can’t receive email")
        self.post.assert_not_called()
        for _ in range(5):
            page = self.ask()
        self.assertContains(page, "already sent a few emails")
        self.assertEqual(len(self.sent()), 3)
        self.assertEqual(Client(enforce_csrf_checks=True).post(PATH, {"email": ME, "news": "on"}).status_code, 403)
        self.assertContains(self.client.get("/app/confirm/forged/"), "expired")
        self.client.post("/app/confirm/forged/")
        self.assertFalse(EmailPreference.objects.exists())

    def test_link_expires(self):
        token = mail.make_link(ME, {"news": True}).split("/confirm/")[1].strip("/")
        self.assertEqual(mail.read_link(token)[0], ME)
        with patch.object(mail, "CONFIRM_AGE", -1):
            self.assertIsNone(mail.read_link(token))

    def test_update_goes_only_to_people_who_chose_that_kind(self):
        self.person(news=True)
        self.person("event-fan@church-member.cz", events=True)
        notice, result = self.publish()
        self.assertEqual(result, "1 sent")
        data = self.sent()[0]
        self.assertEqual((data["to"], data["subject"]), ([{"email": ME}], "News"))
        self.assertIn("Hello &lt;b&gt;all", data["htmlContent"])
        stop = f"/app/unsubscribe/{EmailPreference.objects.get(email=ME).token}/"
        self.assertIn(stop, data["textContent"])
        self.assertIn(stop, data["headers"]["List-Unsubscribe"])
        self.assertEqual(self.publish(make_event()[0])[1], "1 sent")
        self.assertEqual(self.sent()[1]["to"], [{"email": "event-fan@church-member.cz"}])
        notice.refresh_from_db()
        self.assertEqual(notice.emails_sent, 1)

    def test_unsubscribe_and_change_from_an_email(self):
        stop = f"/app/unsubscribe/{self.person().token}/"
        self.client.get(stop)
        self.assertTrue(EmailPreference.objects.exists())
        self.assertContains(self.client.post(stop, {"action": "change"}, follow=True), ME)
        self.assertContains(Client().post(stop), "You’re unsubscribed")
        self.assertEqual(self.publish()[1], "No subscribers")
        self.assertEqual(self.client.post(stop, {"action": "change"}).status_code, 200)

    def test_daily_limit_leaves_room_for_signups(self):
        for n in range(4):
            self.person(f"p{n}@church-member.cz")
        with self.settings(EVENTS_EMAIL_DAILY_LIMIT=mail.KEEP_FOR_SIGNUPS + 3):
            self.assertEqual(self.publish()[1], "3 sent, 1 not sent, daily email limit reached")
            self.assertEqual(notifications.allowance_left(timezone.now()), mail.KEEP_FOR_SIGNUPS)

    def test_failures_are_reported(self):
        self.person()
        self.post.return_value.status_code = 503
        self.assertEqual(self.publish()[1], "0 sent, 1 failed")
        self.assertEqual(self.post.call_count, 2)
        keys = {data["headers"]["idempotencyKey"] for data in self.sent()}
        self.assertEqual(len(keys), 1)

    def test_switch_stops_everything(self):
        self.person()
        with self.settings(EVENTS_LIVE_EMAIL=False):
            self.assertEqual(self.publish()[1], "Email is switched off")
            self.assertContains(self.client.get(PATH), "Email is switched off")
            self.assertContains(self.ask(), "Email is switched off")
        self.post.assert_not_called()

    def test_admin_email_is_separate_from_phone(self):
        self.client.force_login(get_user_model().objects.create_superuser("owner"))
        with patch.object(mail.executor, "submit") as submit, self.captureOnCommitCallbacks(execute=True):
            self.client.post("/staff/bulletin/announcement/add/",
                             {"title": "News", "message": "Test", "email": "on", "confirm": "on"})
        notice = Announcement.objects.get()
        submit.assert_called_once_with(mail.broadcast, notice.pk)
        self.assertEqual(notice.delivery, "In app only")


@override_settings(**LIVE)
class SignupEmailTests(TestCase):
    """Signups email the address people typed (events.notifications)."""

    def setUp(self):
        http = patch("events.notifications.requests.post")
        self.post = http.start()
        self.addCleanup(http.stop)
        self.post.return_value = Mock(status_code=201, json=lambda: {"messageId": "mock"})
        self.event, self.slot = make_event(capacity=50)

    def test_confirmation_reaches_the_person(self):
        signup(self.event, self.slot, email=ME, name="Ana")
        self.assertEqual(notifications.process_outbox()["sent"], 1)
        data = self.post.call_args.kwargs["json"]
        self.assertEqual(data["to"], [{"email": ME}])
        self.assertNotIn("X-Sib-Sandbox", data["headers"])
        self.assertIn("Ana", data["textContent"])
        self.assertIn("/signup/cancel/", data["textContent"])
        self.assertNotIn("sandbox-preview", data["textContent"])
        self.assertTrue(Notification.objects.get().live)

    def test_reserved_address_and_switch_are_never_live(self):
        signup(self.event, self.slot, email="a@example.test")
        with self.settings(EVENTS_LIVE_EMAIL=False):
            signup(self.event, self.slot, email=ME)
            notifications.process_outbox()
        for call in self.post.call_args_list:
            self.assertEqual(call.kwargs["json"]["headers"]["X-Sib-Sandbox"], "drop")
        self.assertFalse(Notification.objects.filter(live=True).exists())

    def test_link_in_a_name_is_not_passed_on(self):
        for name in ("Win at evil.example", "https://evil.example", "a@b.cz"):
            self.assertEqual(notifications.greeting(name), "there")
        self.assertEqual(notifications.greeting(" Jan  Novák "), "Jan Novák")

    def test_limits_wait_instead_of_failing(self):
        signup(self.event, self.slot, email=ME)
        with self.settings(EVENTS_EMAIL_DAILY_LIMIT=0):
            self.assertEqual(notifications.process_outbox()["retry"], 1)
        n = Notification.objects.get()
        self.assertEqual((n.status, n.attempts), (Notification.Status.PENDING, 0))
        self.post.assert_not_called()
        self.assertEqual(notifications.process_outbox(now=timezone.now() + timedelta(hours=2))["sent"], 1)
        with self.settings(EVENTS_EMAIL_RECIPIENT_LIMIT=1):
            other, slot = make_event(slug="other")
            signup(other, slot, email=ME)
            self.assertEqual(notifications.process_outbox()["retry"], 1)
