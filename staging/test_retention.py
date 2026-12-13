"""Retention preview and cleanup. Synthetic data only; account secrets are random per run."""

import io
import json
import secrets
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from church.models import ContactMessage, PrayerRequest
from events.models import Answer, Event, Notification, Registration
from events.tests.helpers import TEST_SETTINGS, make_event

from . import retention
from .models import PendingRequest, PrivacyLog

User = get_user_model()
S = Notification.Status
DAY = timedelta(days=1)
SECOND = timedelta(seconds=1)
HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def zero():
    return dict.fromkeys(retention.KEYS, 0)


@override_settings(STAGING=True, PASSWORD_HASHERS=HASHERS, **TEST_SETTINGS)
class RetentionTests(TestCase):
    def setUp(self):
        self.now = timezone.now().replace(microsecond=0)

    # ------------------------------------------------------------ builders

    def sheet(self, ended, **kwargs):
        """An event that ended ``ended`` ago (negative: in the future)."""
        ends = self.now - ended
        kwargs.setdefault("starts_at", ends - timedelta(hours=2))
        kwargs.setdefault("ends_at", ends)
        return make_event(slug="r-" + uuid.uuid4().hex[:10], **kwargs)

    def booking(self, sheet, outbox=S.SENT, sent_ago=timedelta(0)):
        event, slot = sheet
        tag = uuid.uuid4().hex[:8]
        reg = Registration.objects.create(
            event=event, slot=slot, name=f"Person {tag}", email=f"p-{tag}@example.test", phone="+420 000",
            notes="Synthetic", consent=True, consent_at=self.now, status=Registration.Status.CONFIRMED,
            submission_key=uuid.uuid4())
        Answer.objects.create(registration=reg, field_key=uuid.uuid4(), label="Diet", kind="text", value="None")
        if outbox:
            self.email(event, reg, outbox, sent_ago=sent_ago)
        return reg

    def email(self, event, reg, status, sent_ago=None, updated_ago=timedelta(0)):
        n = Notification.objects.create(
            event=event, registration=reg, kind=Notification.Kind.CONFIRMATION,
            to_email=reg.email if reg else "x@example.test", dedup_key=uuid.uuid4().hex, status=status,
            sent_at=self.now - sent_ago if sent_ago is not None else None)
        Notification.objects.filter(pk=n.pk).update(updated_at=self.now - updated_ago)
        return n

    def contact(self, created_ago, resolved_ago=None):
        m = ContactMessage.objects.create(name="Synthetic", email="c@example.test", topic="Hi", message="Hello")
        ContactMessage.objects.filter(pk=m.pk).update(
            created_at=self.now - created_ago,
            resolved_at=self.now - resolved_ago if resolved_ago is not None else None)
        return m

    def prayer(self, ago):
        p = PrayerRequest.objects.create(request="Synthetic request", name="Synthetic", email="pr@example.test")
        PrayerRequest.objects.filter(pk=p.pk).update(created_at=self.now - ago)
        return p

    def account_request(self, ago, joined_before=timedelta(0), **changes):
        email = f"req-{uuid.uuid4().hex[:8]}@example.test"
        user = User.objects.create_user(username=email, email=email, password=secrets.token_urlsafe(16),
                                        is_active=False)
        pending = PendingRequest.objects.create(user=user)
        when = self.now - ago
        PendingRequest.objects.filter(pk=pending.pk).update(created_at=when)
        User.objects.filter(pk=user.pk).update(date_joined=when - joined_before, **changes)
        return pending

    def log(self, ago):
        entry = PrivacyLog.objects.create(action="erase", counts={"registrations": 1})
        PrivacyLog.objects.filter(pk=entry.pk).update(created_at=self.now - ago)
        return entry

    def run_cleanup(self, apply=True):
        return retention.cleanup(now=self.now, apply=apply)

    def exists(self, obj):
        return type(obj)._default_manager.filter(pk=obj.pk).exists()

    def snapshot(self):
        models = (Event, Registration, Answer, Notification, ContactMessage, PrayerRequest, PendingRequest, User,
                  PrivacyLog)
        return {m.__name__: sorted(m._default_manager.values_list("pk", flat=True)) for m in models}

    # ------------------------------------------------------------ periods

    def test_registration_days_default_and_override(self):
        event, _ = self.sheet(DAY)
        self.assertEqual(retention.registration_days(event), 90)
        event.retention_days = 45
        self.assertEqual(retention.registration_days(event), 45)
        event.retention_days = 0
        self.assertEqual(retention.registration_days(event), 90)

    def test_events_privacy_notice_uses_the_same_period_without_import_cycle(self):
        from events import privacy

        event, _ = self.sheet(DAY, retention_days=12)
        self.assertEqual(privacy.retention_days(event), 12)

    # ------------------------------------------------------------ bookings

    def test_booking_removed_exactly_at_90_days_after_end_with_answers_and_emails(self):
        old = self.booking(self.sheet(90 * DAY))
        fresh = self.booking(self.sheet(90 * DAY - SECOND))
        counts = self.run_cleanup()
        self.assertEqual(counts, {**zero(), "registrations": 1, "notifications": 1})
        self.assertFalse(self.exists(old))
        self.assertFalse(Answer.objects.filter(registration_id=old.pk).exists())
        self.assertFalse(Notification.objects.filter(registration_id=old.pk).exists())
        self.assertTrue(self.exists(fresh))
        self.assertEqual(fresh.answers.count(), 1)
        self.assertTrue(Event.objects.filter(pk=old.event_id).exists())  # the sheet itself stays

    def test_per_sheet_override_shortens_and_lengthens(self):
        short = self.booking(self.sheet(10 * DAY, retention_days=10))
        short_kept = self.booking(self.sheet(10 * DAY - SECOND, retention_days=10))
        long_kept = self.booking(self.sheet(150 * DAY, retention_days=200))
        default_kept = self.booking(self.sheet(50 * DAY))
        self.assertEqual(self.run_cleanup()["registrations"], 1)
        self.assertFalse(self.exists(short))
        for reg in (short_kept, long_kept, default_kept):
            self.assertTrue(self.exists(reg))

    def test_standalone_counts_from_the_deadline(self):
        start, deadline = self.now - 89 * DAY, self.now - 90 * DAY
        standalone = self.booking(self.sheet(0 * DAY, standalone=True, starts_at=start, ends_at=None,
                                             registration_closes_at=deadline))
        dated = self.booking(self.sheet(0 * DAY, starts_at=start, ends_at=None, registration_closes_at=deadline))
        self.assertEqual(self.run_cleanup()["registrations"], 1)
        self.assertFalse(self.exists(standalone))
        self.assertTrue(self.exists(dated))  # an event counts from its end, not its deadline

    def test_no_early_deletion_for_canceled_events_and_future_bookings_stay(self):
        canceled = Event.Status.CANCELED
        future_canceled = self.booking(self.sheet(-5 * DAY, status=canceled))
        recent_canceled = self.booking(self.sheet(89 * DAY, status=canceled))
        future = self.booking(self.sheet(-30 * DAY))
        old_canceled = self.booking(self.sheet(91 * DAY, status=canceled))
        self.assertEqual(self.run_cleanup()["registrations"], 1)
        self.assertFalse(self.exists(old_canceled))
        for reg in (future_canceled, recent_canceled, future):
            self.assertTrue(self.exists(reg))

    def test_bookings_with_queued_or_sending_email_wait_for_a_later_run(self):
        sheet = self.sheet(200 * DAY)
        queued = self.booking(sheet, outbox=S.PENDING)
        sending = self.booking(sheet, outbox=S.SENDING)
        self.email(sheet[0], sending, S.SENT, sent_ago=100 * DAY)  # finished sibling may expire on its own
        self.assertEqual(self.run_cleanup(), {**zero(), "notifications": 1})
        self.assertTrue(self.exists(queued) and self.exists(sending))
        self.assertEqual(Notification.objects.filter(status__in=(S.PENDING, S.SENDING)).count(), 2)
        self.assertEqual(Answer.objects.count(), 2)

        Notification.objects.filter(registration=queued).update(status=S.SENT, sent_at=self.now)
        self.assertEqual(self.run_cleanup(), {**zero(), "registrations": 1, "notifications": 1})
        self.assertFalse(self.exists(queued))
        self.assertTrue(self.exists(sending))

    def test_batches_cover_every_row(self):
        sheet = self.sheet(100 * DAY)
        for _ in range(5):
            self.booking(sheet)
        for _ in range(5):
            self.prayer(40 * DAY)
        with patch.object(retention, "BATCH", 2):
            counts = self.run_cleanup()
        self.assertEqual((counts["registrations"], counts["notifications"], counts["prayers"]), (5, 5, 5))
        self.assertFalse(Registration.objects.exists() or Answer.objects.exists() or PrayerRequest.objects.exists())

    # ------------------------------------------------------------ email records

    def test_finished_emails_expire_after_30_days_queued_and_sending_never(self):
        event, slot = self.sheet(-10 * DAY)
        reg = self.booking((event, slot), outbox=None)
        gone = [
            self.email(event, reg, S.SENT, sent_ago=30 * DAY),
            self.email(event, reg, S.FAILED, updated_ago=30 * DAY),
            self.email(event, None, S.SKIPPED, updated_ago=31 * DAY),  # event-wide record
        ]
        kept = [
            self.email(event, reg, S.SENT, sent_ago=30 * DAY - SECOND),
            self.email(event, reg, S.SENT, sent_ago=DAY, updated_ago=60 * DAY),  # sent_at decides
            self.email(event, reg, S.SKIPPED, updated_ago=30 * DAY - SECOND),
            self.email(event, reg, S.PENDING, updated_ago=400 * DAY),
            self.email(event, reg, S.SENDING, updated_ago=400 * DAY),
        ]
        self.assertEqual(self.run_cleanup(), {**zero(), "notifications": 3})
        self.assertFalse(any(self.exists(n) for n in gone))
        self.assertTrue(all(self.exists(n) for n in kept))
        self.assertTrue(self.exists(reg))

    # ------------------------------------------------------------ messages

    def test_contact_messages_go_90_days_after_resolution_open_ones_never(self):
        resolved = self.contact(200 * DAY, resolved_ago=90 * DAY)
        recent = self.contact(200 * DAY, resolved_ago=90 * DAY - SECOND)
        still_open = self.contact(400 * DAY)
        self.assertEqual(self.run_cleanup(), {**zero(), "contacts": 1})
        self.assertFalse(self.exists(resolved))
        self.assertTrue(self.exists(recent) and self.exists(still_open))

    def test_prayer_requests_go_30_days_after_creation(self):
        old, recent = self.prayer(30 * DAY), self.prayer(30 * DAY - SECOND)
        self.assertEqual(self.run_cleanup(), {**zero(), "prayers": 1})
        self.assertFalse(self.exists(old))
        self.assertTrue(self.exists(recent))

    # ------------------------------------------------------------ account requests

    def test_only_untouched_stale_requests_are_removed_with_their_account(self):
        stale = self.account_request(30 * DAY)
        recent = self.account_request(30 * DAY - SECOND)
        group = Group.objects.create(name="Synthetic role")
        kept = [
            recent,
            self.account_request(40 * DAY, last_login=self.now - 35 * DAY),
            self.account_request(40 * DAY, is_active=True),
            self.account_request(40 * DAY, is_staff=True),
            self.account_request(40 * DAY, is_superuser=True),
            self.account_request(40 * DAY, first_name="Synthetic"),
            self.account_request(40 * DAY, email="changed@example.test"),
            self.account_request(40 * DAY, joined_before=2 * DAY),  # existed before the request
        ]
        grouped = self.account_request(40 * DAY)
        grouped.user.groups.add(group)
        organizer = self.account_request(40 * DAY)
        self.sheet(-DAY)[0].organizers.add(organizer.user)
        kept += [grouped, organizer]

        self.assertEqual(self.run_cleanup(), {**zero(), "requests": 1})
        self.assertFalse(PendingRequest.objects.filter(pk=stale.pk).exists())
        self.assertFalse(User.objects.filter(pk=stale.user_id).exists())
        for pending in kept:
            self.assertTrue(PendingRequest.objects.filter(pk=pending.pk).exists())
            self.assertTrue(User.objects.filter(pk=pending.user_id).exists())
        self.assertEqual(self.run_cleanup(), zero())

    # ------------------------------------------------------------ logs

    def test_logs_pruned_at_90_days_and_cleanup_log_holds_counts_only(self):
        old, recent = self.log(90 * DAY), self.log(90 * DAY - SECOND)
        reg = self.booking(self.sheet(100 * DAY))
        counts = self.run_cleanup()
        self.assertEqual(counts, {**zero(), "registrations": 1, "notifications": 1, "logs": 1})
        self.assertFalse(self.exists(old))
        self.assertTrue(self.exists(recent))
        entry = PrivacyLog.objects.get(action="cleanup")
        self.assertIsNone(entry.actor_id)
        self.assertEqual(entry.counts, counts)
        self.assertTrue(all(type(v) is int for v in entry.counts.values()))
        dumped = json.dumps(entry.counts)
        for private in ("@", reg.name, reg.email, "Synthetic"):
            self.assertNotIn(private, dumped)

    # ------------------------------------------------------------ preview, idempotence, guard

    def scenario(self):
        self.booking(self.sheet(100 * DAY))
        self.booking(self.sheet(10 * DAY))
        self.booking(self.sheet(100 * DAY), outbox=S.PENDING)
        event, slot = self.sheet(-DAY)
        self.email(event, self.booking((event, slot), outbox=None), S.FAILED, updated_ago=45 * DAY)
        self.contact(200 * DAY, resolved_ago=100 * DAY)
        self.contact(200 * DAY)
        self.prayer(31 * DAY)
        self.prayer(DAY)
        self.account_request(31 * DAY)
        self.account_request(31 * DAY, last_login=self.now)
        self.log(100 * DAY)

    def test_preview_changes_nothing_and_matches_apply_then_repeat_is_a_no_op(self):
        self.scenario()
        before = self.snapshot()
        preview = self.run_cleanup(apply=False)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(PrivacyLog.objects.filter(action="cleanup").exists())
        expected = {"registrations": 1, "notifications": 2, "contacts": 1, "prayers": 1, "requests": 1, "logs": 1}
        self.assertEqual(preview, expected)
        self.assertEqual(self.run_cleanup(), preview)
        self.assertEqual(PrivacyLog.objects.filter(action="cleanup").count(), 1)
        self.assertEqual(self.run_cleanup(apply=False), zero())
        self.assertEqual(self.run_cleanup(), zero())
        self.assertEqual(PrivacyLog.objects.filter(action="cleanup").count(), 1)  # nothing to log

    @override_settings(STAGING=False)
    def test_apply_refused_outside_staging(self):
        self.scenario()
        before = self.snapshot()
        with self.assertRaises(retention.CleanupNotAllowed):
            self.run_cleanup()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.run_cleanup(apply=False)["registrations"], 1)  # preview still works

    def test_naive_time_is_rejected(self):
        with self.assertRaises(ValueError):
            retention.cleanup(now=timezone.make_naive(self.now))

    # ------------------------------------------------------------ command

    def command(self, *args):
        out = io.StringIO()
        call_command("privacy_cleanup", *args, stdout=out)
        return out.getvalue()

    def test_command_previews_by_default_and_prints_counts_only(self):
        reg = self.booking(self.sheet(100 * DAY))
        before = self.snapshot()
        output = self.command()
        self.assertEqual(self.snapshot(), before)
        self.assertIn("Preview", output)
        self.assertIn("registrations: 1", output)
        self.assertNotIn(reg.email, output)
        self.assertNotIn(reg.name, output)

    def test_command_applies_only_with_flag(self):
        reg = self.booking(self.sheet(100 * DAY))
        output = self.command("--apply")
        self.assertIn("Deleted", output)
        self.assertFalse(self.exists(reg))

    @override_settings(STAGING=False)
    def test_command_apply_refused_outside_staging(self):
        reg = self.booking(self.sheet(100 * DAY))
        with self.assertRaises(CommandError):
            self.command("--apply")
        self.assertTrue(self.exists(reg))
