from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from events import notifications, services, tokens
from events.models import Event, Notification, Registration
from events.notifications import BREVO_URL, BrevoBackend, Message, SinkBackend

from .helpers import TEST_SETTINGS, FlakyBackend, RejectingBackend, make_event, signup

N = Notification.Status
K = Notification.Kind


@override_settings(**TEST_SETTINGS)
class OutboxTests(TestCase):
    def setUp(self):
        SinkBackend.outbox.clear()
        FlakyBackend.calls, FlakyBackend.sent, FlakyBackend.fail_times = 0, [], 1
        self.event, self.slot = make_event(capacity=1)

    def test_confirmation_via_sink_when_no_key(self):
        reg = signup(self.event, self.slot).registration
        stats = notifications.process_outbox()
        self.assertEqual(stats["sent"], 1)
        msg = SinkBackend.outbox[-1]
        self.assertEqual(msg.to, reg.email)
        self.assertIn("You're registered", msg.subject)
        self.assertIn("/signup/cancel/", msg.text)
        self.assertIn("https://staging.example.test", msg.text)
        self.assertIn("calendar.ics", msg.text)
        self.assertEqual(msg.attachments[0][0], "event.ics")
        # Token in the email resolves to this registration.
        token = msg.text.split("/signup/cancel/")[1].split("/")[0]
        self.assertEqual(tokens.read(token, tokens.CANCEL), str(reg.public_id))
        self.assertEqual(notifications.process_outbox()["sent"], 0)  # no duplicate send

    def test_send_on_commit(self):
        with override_settings(EVENTS_SEND_ON_COMMIT=True):
            with self.captureOnCommitCallbacks(execute=True):
                signup(self.event, self.slot)
        self.assertEqual(Notification.objects.get().status, N.SENT)
        self.assertEqual(len(SinkBackend.outbox), 1)

    @override_settings(EVENTS_EMAIL_BACKEND="events.tests.helpers.FlakyBackend")
    def test_failed_send_is_retried_without_duplicates(self):
        reg = signup(self.event, self.slot).registration
        self.assertEqual(notifications.process_outbox()["retry"], 1)
        n = Notification.objects.get()
        self.assertEqual(n.status, N.PENDING)
        self.assertGreater(n.next_attempt_at, timezone.now())
        self.assertIn("503", n.last_error)
        # Not due yet: nothing happens.
        self.assertEqual(notifications.process_outbox()["sent"], 0)
        later = n.next_attempt_at + timedelta(seconds=1)
        self.assertEqual(notifications.process_outbox(now=later)["sent"], 1)
        n.refresh_from_db()
        self.assertEqual((n.status, n.attempts), (N.SENT, 2))
        self.assertEqual(len(FlakyBackend.sent), 1)
        self.assertEqual(Registration.objects.filter(pk=reg.pk).count(), 1)

    @override_settings(EVENTS_EMAIL_BACKEND="events.tests.helpers.FlakyBackend", EVENTS_EMAIL_MAX_ATTEMPTS=2)
    def test_gives_up_after_max_attempts_then_manual_retry(self):
        FlakyBackend.fail_times = 99
        signup(self.event, self.slot)
        now = timezone.now()
        notifications.process_outbox(now=now)
        notifications.process_outbox(now=now + timedelta(hours=1))
        n = Notification.objects.get()
        self.assertEqual(n.status, N.FAILED)
        self.assertEqual(notifications.retry(Notification.objects.all()), 1)
        n.refresh_from_db()
        self.assertEqual((n.status, n.attempts), (N.PENDING, 0))

    @override_settings(EVENTS_EMAIL_BACKEND="events.tests.helpers.RejectingBackend")
    def test_permanent_failure_is_marked_and_redacted(self):
        signup(self.event, self.slot)
        self.assertEqual(notifications.process_outbox()["failed"], 1)
        n = Notification.objects.get()
        self.assertEqual(n.status, N.FAILED)
        self.assertNotIn("@", n.last_error)

    def test_stale_sending_lease_is_reclaimed(self):
        signup(self.event, self.slot)
        Notification.objects.update(status=N.SENDING, locked_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(notifications.process_outbox()["sent"], 1)

    def test_no_confirmation_after_cancel_before_send(self):
        reg = signup(self.event, self.slot).registration
        services.cancel(reg)
        stats = notifications.process_outbox()
        self.assertEqual(stats["skipped"], 1)  # confirmation skipped
        self.assertEqual(stats["sent"], 1)  # cancellation sent
        self.assertIn("canceled", SinkBackend.outbox[-1].subject)

    def test_reminders_exclude_canceled_and_dedup(self):
        event, slot = make_event(slug="soon", capacity=5, days=1)
        keep = signup(event, slot, email="keep@example.test").registration
        gone = signup(event, slot, email="gone@example.test").registration
        services.cancel(gone)
        self.assertEqual(services.queue_reminders(), 1)
        self.assertEqual(services.queue_reminders(), 0)
        reminder = Notification.objects.get(kind=K.REMINDER)
        self.assertEqual(reminder.registration, keep)
        # Far-future event gets no reminder.
        self.assertFalse(Notification.objects.filter(kind=K.REMINDER, event=self.event).exists())

    def test_event_change_and_cancel_notices(self):
        reg = signup(self.event, self.slot, email="a@example.test").registration
        waiting = signup(self.event, self.slot, email="b@example.test").registration
        gone = signup(self.event, self.slot, email="c@example.test").registration
        services.cancel(gone)
        self.event.location = "New hall"
        self.event.save()
        self.assertEqual(services.notify_event_update(self.event, ["location"]), 2)
        self.event.starts_at += timedelta(hours=1)
        self.event.save()
        services.notify_event_update(self.event, ["starts_at"])
        changed = Notification.objects.filter(kind=K.EVENT_CHANGED)
        self.assertEqual(changed.count(), 4)
        self.assertEqual(changed.filter(status=N.SKIPPED).count(), 2)  # superseded
        self.assertEqual({n.registration_id for n in changed.filter(status=N.PENDING)}, {reg.pk, waiting.pk})
        # Non-material edit sends nothing.
        self.assertEqual(services.notify_event_update(self.event, ["summary"]), 0)
        self.event.status = Event.Status.CANCELED
        self.event.save()
        self.assertEqual(services.notify_event_update(self.event, ["status"], Event.Status.SCHEDULED), 2)
        notifications.process_outbox()
        subjects = [m.subject for m in SinkBackend.outbox]
        self.assertTrue(any(s.startswith("Canceled:") for s in subjects))
        self.assertFalse(any(s.startswith("Updated details") for s in subjects))  # canceled supersedes

    def test_process_notifications_command(self):
        signup(self.event, self.slot)
        call_command("process_notifications", stdout=mock.MagicMock())
        self.assertEqual(Notification.objects.get().status, N.SENT)


class BrevoTests(TestCase):
    @override_settings(**TEST_SETTINGS)
    def test_sandbox_excludes_attendee_data_and_working_booking_links(self):
        event, slot = make_event()
        signup(event, slot, email="trial-person@example.test", name="Private Test Name")
        backend = BrevoBackend("mock", "sender@example.test")
        response = mock.Mock(status_code=201)
        response.json.return_value = {"messageId": "sandbox-accepted"}
        with mock.patch("events.notifications.requests.post", return_value=response) as post, \
                mock.patch("events.notifications.tokens.make", side_effect=AssertionError("unexpected signing")):
            self.assertEqual(notifications.process_outbox(backend=backend)["sent"], 1)
        data = post.call_args.kwargs["json"]
        self.assertEqual(data["headers"]["X-Sib-Sandbox"], "drop")
        self.assertEqual(data["to"], [{"email": "signup@example.test"}])
        self.assertNotIn("Private Test Name", str(data))
        self.assertNotIn("trial-person", str(data))
        self.assertIn("/cancel/sandbox-preview/", data["textContent"])
        self.assertEqual(data["attachment"][0]["name"], "event.ics")
        self.assertEqual(Notification.objects.get().provider_message_id, "sandbox-accepted")

    def _message(self):
        return Message(to="x@example.test", subject="S", text="T", html="<p>T</p>", tag="t",
                       attachments=[("event.ics", b"BEGIN:VCALENDAR")])

    def test_https_sandbox_payload(self):
        backend = BrevoBackend("key-123", "events@example.test")
        response = mock.Mock(status_code=201)
        response.json.return_value = {"messageId": "<abc@brevo>"}
        with mock.patch("events.notifications.requests.post", return_value=response) as post:
            self.assertEqual(backend.send(self._message()), "<abc@brevo>")
        url = post.call_args.args[0]
        kwargs = post.call_args.kwargs
        self.assertTrue(url.startswith("https://"))
        self.assertEqual(url, BREVO_URL)
        self.assertEqual(kwargs["headers"]["api-key"], "key-123")
        self.assertEqual(kwargs["json"]["headers"], {"X-Sib-Sandbox": "drop"})
        self.assertEqual(kwargs["json"]["attachment"][0]["name"], "event.ics")

    def test_error_classification(self):
        backend = BrevoBackend("k", "e@example.test")
        for code, exc in ((503, notifications.TransientSendError), (429, notifications.TransientSendError),
                          (400, notifications.PermanentSendError)):
            with mock.patch("events.notifications.requests.post",
                            return_value=mock.Mock(status_code=code, text="err")):
                with self.assertRaises(exc):
                    backend.send(self._message())

    @override_settings(BREVO_API_KEY="", BREVO_SENDER_EMAIL="x@example.test", EVENTS_EMAIL_BACKEND=None)
    def test_missing_key_uses_sink(self):
        self.assertIsInstance(notifications.get_backend(), SinkBackend)

    @override_settings(BREVO_API_KEY="k", BREVO_SENDER_EMAIL="x@example.test", EVENTS_EMAIL_BACKEND=None)
    def test_key_uses_brevo(self):
        self.assertIsInstance(notifications.get_backend(), BrevoBackend)
