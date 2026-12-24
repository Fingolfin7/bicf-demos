from datetime import date, time, timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from church.models import EventPage
from church.tests.utils import make_site_tree
from events.conf import local_tz
from events.models import Event
from events.tests.helpers import make_event, prague
from staging.models import Scheduler

from . import alerts, ticker
from .models import Announcement, ScheduledAlert

R = ScheduledAlert.Repeat


class TimingTests(TestCase):
    def times(self, first, repeat, count, until=None):
        alert, found, after = ScheduledAlert(first_at=first, repeat=repeat, repeat_until=until), [], first - timedelta(seconds=1)
        for _ in range(count):
            after = alerts.next_time(alert, after)
            found.append(after and after.astimezone(local_tz()).strftime("%d.%m. %H:%M"))
            if after is None:
                break
        return found

    def test_once(self):
        self.assertEqual(self.times(prague(2027, 1, 8, 18), R.NEVER, 2), ["08.01. 18:00", None])

    def test_weekly_keeps_the_clock_time_when_summer_time_starts(self):
        self.assertEqual(self.times(prague(2027, 3, 26, 18), R.WEEKLY, 2), ["26.03. 18:00", "02.04. 18:00"])
        self.assertEqual(self.times(prague(2027, 3, 26, 18), R.FORTNIGHTLY, 2), ["26.03. 18:00", "09.04. 18:00"])

    def test_monthly_is_the_same_weekday_and_skips_months_without_a_fifth(self):
        self.assertEqual(self.times(prague(2027, 1, 1, 9), R.MONTHLY, 3), ["01.01. 09:00", "05.02. 09:00", "05.03. 09:00"])
        self.assertEqual(self.times(prague(2027, 1, 29, 9), R.MONTHLY, 2), ["29.01. 09:00", "30.04. 09:00"])

    def test_until_is_included(self):
        self.assertEqual(self.times(prague(2027, 1, 8, 18), R.WEEKLY, 5, date(2027, 1, 15)),
                         ["08.01. 18:00", "15.01. 18:00", None])


class RunTests(TestCase):
    def setUp(self):
        for name in ("push", "mail"):
            p = patch(f"bulletin.alerts.{name}.executor.submit")
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.now = timezone.now()

    def plan(self, **kwargs):
        kwargs.setdefault("title", "Prayer night")
        if "days_before" not in kwargs:
            kwargs.setdefault("message", "Come along")
            kwargs.setdefault("first_at", self.now - timedelta(minutes=2))
            kwargs.setdefault("next_at", kwargs["first_at"])
        return ScheduledAlert.objects.create(**kwargs)

    def test_due_alert_goes_out_exactly_once(self):
        plan = self.plan(email=True)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(alerts.run_due(self.now), 1)
            self.assertEqual(alerts.run_due(self.now), 0)
        notice = Announcement.objects.get()
        self.assertEqual((notice.title, notice.message), ("Prayer night", "Come along"))
        self.push.assert_called_once()
        self.mail.assert_called_once()
        plan.refresh_from_db()
        self.assertIsNone(plan.next_at)
        self.assertEqual(plan.last_sent_at, self.now)

    def test_repeat_moves_on(self):
        plan = self.plan(repeat=R.WEEKLY)
        alerts.run_due(self.now)
        plan.refresh_from_db()
        self.assertGreater(plan.next_at, self.now + timedelta(days=6))

    def test_late_paused_and_future_alerts_stay_silent(self):
        late = self.plan(first_at=self.now - timedelta(hours=4))
        self.plan(paused=True)
        self.plan(first_at=self.now + timedelta(minutes=5))
        self.assertEqual(alerts.run_due(self.now), 0)
        self.assertFalse(Announcement.objects.exists())
        late.refresh_from_db()
        self.assertIn("more than 3 hours late", late.note)

    def test_reminder_follows_the_event_and_writes_its_own_text(self):
        event, _ = make_event(starts_at=prague(2027, 5, 10, 17), time_note="")
        plan = self.plan(title="Potluck", event=event, days_before=1, at_time=time(18), next_at=prague(2027, 5, 9, 18))
        event.starts_at = prague(2027, 5, 12, 17)
        event.save()
        self.assertEqual(alerts.run_due(prague(2027, 5, 9, 18, 1)), 0)
        plan.refresh_from_db()
        self.assertEqual(plan.next_at, prague(2027, 5, 11, 18))
        self.assertEqual(alerts.run_due(prague(2027, 5, 11, 18, 1)), 1)
        self.assertEqual(Announcement.objects.get().message, "Tomorrow, 17:00 · Maják Center")
        self.assertEqual(alerts.run_due(prague(2027, 5, 11, 18, 2)), 0)

    def test_nothing_goes_out_for_a_canceled_event(self):
        event, _ = make_event()
        plan = self.plan(event=event)
        Event.objects.filter(pk=event.pk).update(status=Event.Status.CANCELED)
        self.assertEqual(alerts.run_due(self.now), 0)
        plan.refresh_from_db()
        self.assertIn("the event is canceled", plan.note)

    def test_one_broken_alert_does_not_stop_the_next(self):
        self.plan(title="A")
        self.plan(title="B")
        real = alerts.announce
        with patch("bulletin.alerts.announce", side_effect=lambda a, now: 1 / 0 if a.title == "A" else real(a, now)), \
                self.assertLogs("bulletin.alerts", "ERROR"):
            self.assertEqual(alerts.run_due(self.now), 1)
        self.assertEqual(Announcement.objects.get().title, "B")

    def test_background_check_wakes_for_the_next_alert(self):
        self.plan()
        self.plan(title="Soon", first_at=timezone.now() + timedelta(seconds=60))
        self.assertLessEqual(ticker.check(), 60)
        self.assertEqual(Announcement.objects.count(), 1)


class DeskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_site_tree()
        call_command("setup_church_roles", stdout=StringIO())
        cls.editor = User.objects.create_user("editor")
        cls.editor.groups.add(Group.objects.get(name="Editors"))
        cls.reader = User.objects.create_user("reader")
        cls.reader.groups.add(Group.objects.get(name="Contact inbox"))
        cls.page = EventPage.objects.get(slug="carols")

    def setUp(self):
        for name in ("push", "mail"):
            p = patch(f"bulletin.alerts.{name}.executor.submit")
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.client.force_login(self.editor)
        self.tomorrow = timezone.localdate(timezone.now(), local_tz()) + timedelta(days=1)

    def add(self, **data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("alerts_add"), {"title": "Hello", "message": "Hi", "phone": "on", **data})

    def test_only_people_with_the_permission(self):
        plan = ScheduledAlert.objects.create(title="x", first_at=timezone.now(), next_at=timezone.now())
        self.client.force_login(self.reader)
        for url in (reverse("alerts_index"), reverse("alerts_add"), reverse("alerts_edit", args=[plan.pk])):
            self.assertNotEqual(self.client.get(url).status_code, 200, url)
        self.client.post(reverse("alerts_change", args=[plan.pk]), {"action": "delete"})
        self.assertTrue(ScheduledAlert.objects.exists())

    def test_send_now_with_email(self):
        self.assertRedirects(self.add(when="now", email="on"), reverse("alerts_index"))
        self.push.assert_called_once()
        self.mail.assert_called_once()
        self.assertContains(self.client.get(reverse("alerts_index")), "Hello")

    def test_schedule_edit_pause_resume_delete(self):
        self.add(when="at", date=self.tomorrow.isoformat(), time="18:00", repeat="week")
        plan = ScheduledAlert.objects.get()
        self.assertEqual(plan.next_at, alerts.at(self.tomorrow, time(18)))
        self.assertEqual(plan.created_by, self.editor)
        self.push.assert_not_called()
        url = reverse("alerts_edit", args=[plan.pk])
        self.assertContains(self.client.get(url), 'value="18:00"')
        self.client.post(url, {"title": "Hello", "message": "Changed", "phone": "on", "when": "at",
                               "date": self.tomorrow.isoformat(), "time": "19:30"})
        plan.refresh_from_db()
        self.assertEqual((plan.message, plan.next_at, plan.repeat), ("Changed", alerts.at(self.tomorrow, time(19, 30)), ""))
        change = reverse("alerts_change", args=[plan.pk])
        for action, paused in (("pause", True), ("resume", False)):
            self.client.post(change, {"action": action})
            plan.refresh_from_db()
            self.assertIs(plan.paused, paused)
        self.client.post(change, {"action": "delete"})
        self.assertFalse(ScheduledAlert.objects.exists())

    def test_reminder_for_an_event_page(self):
        self.add(when="before", link=f"page:{self.page.pk}", message="", days_before="1", before_time="18:00")
        plan = ScheduledAlert.objects.get()
        self.assertEqual(plan.next_at, alerts.at(self.page.date - timedelta(days=1), time(18)))

    def test_mistakes_are_explained(self):
        yesterday = self.tomorrow - timedelta(days=2)
        for data, text in (({"when": "now", "message": ""}, "Write a message"),
                           ({"when": "at"}, "Choose a date."),
                           ({"when": "at", "date": yesterday.isoformat(), "time": "10:00"}, "already passed"),
                           ({"when": "before"}, "Choose the event"),
                           ({"when": "now", "link": "page:999999"}, "")):
            response = self.add(**data)
            self.assertContains(response, text, status_code=400)
        self.assertFalse(ScheduledAlert.objects.exists() or Announcement.objects.exists())

    def test_timer_key_is_for_superusers_and_shown_once(self):
        url = reverse("alerts_timer")
        self.assertNotEqual(self.client.get(url).status_code, 200)
        self.client.force_login(User.objects.create_superuser("root"))
        page = self.client.post(url)
        key = page.context["key"]
        self.assertContains(page, key)
        self.assertNotIn(key, Scheduler.objects.values_list("digest", flat=True))
        self.assertNotContains(self.client.get(url), key)
        with patch("events.notifications.run_scheduler", return_value={}):
            self.assertEqual(self.client.post("/tasks/tick/", headers={"authorization": f"Bearer {key}"}).status_code // 100, 2)
