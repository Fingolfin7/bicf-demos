import io
import tempfile
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings

from events import ics
from events.management.commands.seed_events import parse_when
from events.models import Event, Registration, Slot

from .helpers import TEST_SETTINGS, prague


@override_settings(**TEST_SETTINGS)
class CalendarTests(TestCase):
    def test_winter_prague_time_in_utc(self):
        event = Event.objects.create(slug="carols", title="Carols, by candlelight", starts_at=prague(2026, 12, 20, 17, 0),
                                     location="Maják Center")
        text = ics.build_ics(event)
        self.assertIn("DTSTART:20261220T160000Z", text)
        self.assertIn("DTEND:20261220T180000Z", text)
        self.assertIn("SUMMARY:Carols\\, by candlelight", text)
        self.assertIn("UID:event-%d@staging.example.test" % event.pk, text)
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split("\r\n")))

    def test_summer_time_offset(self):
        event = Event.objects.create(slug="hike", title="Hike", starts_at=prague(2027, 7, 3, 9, 30),
                                     ends_at=prague(2027, 7, 3, 16, 0))
        text = ics.build_ics(event)
        self.assertIn("DTSTART:20270703T073000Z", text)
        self.assertIn("DTEND:20270703T140000Z", text)
        self.assertIn("20270703T073000Z%2F20270703T140000Z", ics.google_calendar_url(event))

    def test_all_day(self):
        event = Event.objects.create(slug="rota", title="Rota", starts_at=prague(2027, 1, 31, 0, 0), all_day=True)
        text = ics.build_ics(event)
        self.assertIn("DTSTART;VALUE=DATE:20270131", text)
        self.assertIn("DTEND;VALUE=DATE:20270201", text)

    def test_canceled_status(self):
        event = Event.objects.create(slug="x", title="X", starts_at=prague(2027, 1, 1, 10, 0),
                                     status=Event.Status.CANCELED)
        self.assertIn("STATUS:CANCELLED", ics.build_ics(event))


class ParseWhenTests(TestCase):
    def test_weekend_range(self):
        start, end, all_day = parse_when(date(2027, 3, 19), "Friday 18:00 to Sunday 14:00")
        self.assertEqual(start, prague(2027, 3, 19, 18, 0))
        self.assertEqual(end, prague(2027, 3, 21, 14, 0))
        self.assertFalse(all_day)

    def test_no_time_is_all_day(self):
        start, end, all_day = parse_when(date(2026, 11, 29), "after the service")
        self.assertTrue(all_day)
        self.assertIsNone(end)


SIGNUP = """title: Potluck signup
intro: Tell us what you'll bring.
date: 2027-11-28
closes: 2027-11-26
slots:
  - label: Main dish
    note: Warm
    capacity: 8
    taken: 5
  - label: Dessert
    capacity: 6
    taken: 6
"""

EVENT_MD = """---
title: Thanksgiving potluck
date: 2027-11-28
time: "13:00"
location: Maják Center
summary: Our biggest meal.
signup: potluck
---

Body text.
"""


class SeedTests(TestCase):
    def _write(self, root):
        (root / "signups").mkdir()
        (root / "events").mkdir()
        (root / "signups" / "potluck.yml").write_text(SIGNUP, encoding="utf-8")
        (root / "signups" / "rota.yml").write_text(
            "title: Rota\ndate: 2027-01-31\nslots:\n  - label: Sunday\n    capacity: 2\n    taken: 2\n", encoding="utf-8")
        (root / "events" / "thanksgiving.md").write_text(EVENT_MD, encoding="utf-8")

    def test_import_and_repeat_preserves_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root)
            call_command("seed_events", source=str(root), stdout=io.StringIO())
            event = Event.objects.get(slug="potluck")
            self.assertEqual(event.title, "Thanksgiving potluck")
            self.assertEqual(event.starts_at, prague(2027, 11, 28, 13, 0))
            self.assertEqual(event.registration_closes_at, prague(2027, 11, 26, 23, 59))
            self.assertEqual(event.location, "Maják Center")
            self.assertTrue(event.is_sample)
            self.assertEqual(list(event.slots.values_list("label", "capacity")), [("Main dish", 8), ("Dessert", 6)])
            self.assertEqual(Registration.objects.count(), 0)  # demo counts ignored
            self.assertTrue(Event.objects.get(slug="rota").all_day)
            keys = set(Slot.objects.values_list("key", flat=True))

            event.title = "Volunteer edit"
            event.save()
            call_command("seed_events", source=str(root), stdout=io.StringIO())
            event.refresh_from_db()
            self.assertEqual(event.title, "Volunteer edit")
            self.assertEqual(set(Slot.objects.values_list("key", flat=True)), keys)

    def test_real_repository_content_imports(self):
        source = Path(settings.BASE_DIR) / "src" / "content"
        if not (source / "signups").is_dir():
            self.skipTest("No src/content in this checkout")
        call_command("seed_events", source=str(source), stdout=io.StringIO())
        weekend = Event.objects.get(slug="church-weekend")
        self.assertEqual(weekend.starts_at, prague(2027, 3, 19, 18, 0))
        self.assertEqual(weekend.ends_at, prague(2027, 3, 21, 14, 0))
        self.assertEqual(Event.objects.get(slug="christmas-volunteers").title, "Carols by candlelight")
        self.assertTrue(Event.objects.get(slug="coffee-rota").all_day)
