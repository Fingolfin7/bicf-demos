import threading
import unittest
import uuid
from datetime import timedelta

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from events import services
from events.models import Event, Notification, Registration, Slot

from .helpers import TEST_SETTINGS, make_event, signup

R = Registration.Status
K = Notification.Kind


@override_settings(**TEST_SETTINGS)
class RegistrationTests(TestCase):
    def test_last_place_then_waitlist(self):
        event, slot = make_event(capacity=1)
        first = signup(event, slot, email="a@example.test")
        second = signup(event, slot, email="b@example.test")
        self.assertEqual(first.registration.status, R.CONFIRMED)
        self.assertEqual(second.registration.status, R.WAITLISTED)
        self.assertEqual(services.held_count(slot), 1)
        kinds = set(Notification.objects.values_list("kind", flat=True))
        self.assertEqual(kinds, {K.CONFIRMATION, K.WAITLISTED})

    def test_full_without_waitlist_is_rejected(self):
        event, slot = make_event(capacity=1, waitlist=False)
        signup(event, slot, email="a@example.test")
        with self.assertRaises(services.SlotFull):
            signup(event, slot, email="b@example.test")
        self.assertEqual(Registration.objects.count(), 1)

    def test_retry_with_same_submission_key_is_idempotent(self):
        event, slot = make_event(capacity=5)
        key = uuid.uuid4()
        a = signup(event, slot, key=key)
        b = signup(event, slot, key=key)
        self.assertTrue(a.created)
        self.assertTrue(b.duplicate)
        self.assertEqual(a.registration.pk, b.registration.pk)
        self.assertEqual(Registration.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_same_email_twice_returns_existing(self):
        event, slot = make_event(capacity=5)
        a = signup(event, slot, email="Ann@Example.test")
        b = signup(event, slot, email="ann@example.test ")
        self.assertTrue(b.duplicate)
        self.assertEqual(a.registration.pk, b.registration.pk)

    def test_deadline_enforced(self):
        event, slot = make_event(registration_closes_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(services.RegistrationClosed):
            signup(event, slot)

    def test_canceled_or_unpublished_event_closed(self):
        event, slot = make_event(status=Event.Status.CANCELED)
        with self.assertRaises(services.RegistrationClosed):
            signup(event, slot)

    def test_inactive_slot_rejected(self):
        event, slot = make_event()
        Slot.objects.filter(pk=slot.pk).update(is_active=False)
        with self.assertRaises(services.RegistrationError):
            signup(event, slot)

    def test_consent_required(self):
        event, slot = make_event()
        with self.assertRaises(services.RegistrationError):
            services.register(event=event, slot_key=str(slot.key), name="A", email="a@example.test",
                              consent=False, submission_key=uuid.uuid4())

    def test_renaming_and_reordering_slot_keeps_registrations(self):
        event, slot = make_event(capacity=3)
        reg = signup(event, slot).registration
        key = slot.key
        Slot.objects.create(event=event, label="New first", capacity=1, position=0)
        slot.label, slot.position = "Puddings", 5
        slot.save()
        reg.refresh_from_db()
        self.assertEqual(reg.slot.key, key)
        self.assertEqual(reg.slot.label, "Puddings")


@override_settings(**TEST_SETTINGS)
class WaitlistTests(TestCase):
    def setUp(self):
        self.event, self.slot = make_event(capacity=1)
        self.a = signup(self.event, self.slot, email="a@example.test").registration
        self.b = signup(self.event, self.slot, email="b@example.test").registration
        self.c = signup(self.event, self.slot, email="c@example.test").registration

    def test_cancel_offers_place_to_next_in_line(self):
        self.assertTrue(services.cancel(self.a))
        self.b.refresh_from_db()
        self.c.refresh_from_db()
        self.assertEqual(self.b.status, R.OFFERED)
        self.assertEqual(self.c.status, R.WAITLISTED)
        self.assertIsNotNone(self.b.offer_expires_at)
        self.assertTrue(Notification.objects.filter(registration=self.b, kind=K.OFFER).exists())
        self.assertTrue(Notification.objects.filter(registration=self.a, kind=K.CANCELLATION).exists())
        # An offered place is held: a new person cannot take it.
        d = signup(self.event, self.slot, email="d@example.test").registration
        self.assertEqual(d.status, R.WAITLISTED)

    def test_accept_offer_confirms(self):
        services.cancel(self.a)
        self.b.refresh_from_db()
        self.assertEqual(services.accept_offer(self.b), R.CONFIRMED)
        self.assertEqual(services.held_count(self.slot), 1)

    def test_offer_expiry_moves_to_next(self):
        services.cancel(self.a)
        self.b.refresh_from_db()
        later = self.b.offer_expires_at + timedelta(seconds=1)
        services.refresh_all_waitlists(now=later)
        self.b.refresh_from_db()
        self.c.refresh_from_db()
        self.assertEqual(self.b.status, R.EXPIRED)
        self.assertEqual(self.c.status, R.OFFERED)
        self.assertEqual(services.accept_offer(self.b, now=later), R.EXPIRED)
        self.assertEqual(services.held_count(self.slot), 1)

    def test_cancel_is_idempotent(self):
        self.assertTrue(services.cancel(self.a))
        self.assertFalse(services.cancel(self.a))
        self.assertEqual(Notification.objects.filter(kind=K.CANCELLATION).count(), 1)

    def test_capacity_increase_offers_places(self):
        Slot.objects.filter(pk=self.slot.pk).update(capacity=3)
        offered = services.refresh_slot(self.slot.pk)
        self.assertEqual({r.pk for r in offered}, {self.b.pk, self.c.pk})

    def test_never_overbooked(self):
        services.cancel(self.a)
        self.b.refresh_from_db()
        services.accept_offer(self.b)
        services.refresh_all_waitlists()
        self.assertLessEqual(services.held_count(self.slot), self.slot.capacity)


@unittest.skipUnless(connection.vendor == "postgresql", "Row locks need PostgreSQL")
@override_settings(**TEST_SETTINGS)
class ConcurrencyTests(TransactionTestCase):
    def test_two_people_claim_last_place(self):
        event, slot = make_event(capacity=1, waitlist=False)
        barrier = threading.Barrier(2)
        results, errors = [], []

        def worker(email):
            try:
                barrier.wait()
                results.append(signup(event, slot, email=email).registration.status)
            except services.SlotFull:
                errors.append(email)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(f"{n}@example.test",)) for n in "ab"]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [R.CONFIRMED])
        self.assertEqual(len(errors), 1)
        self.assertEqual(Registration.objects.filter(status=R.CONFIRMED).count(), 1)

    def test_concurrent_duplicate_submission(self):
        event, slot = make_event(capacity=5)
        key = uuid.uuid4()
        barrier = threading.Barrier(3)
        ids = []

        def worker():
            try:
                barrier.wait()
                ids.append(signup(event, slot, key=key).registration.pk)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(Registration.objects.count(), 1)
