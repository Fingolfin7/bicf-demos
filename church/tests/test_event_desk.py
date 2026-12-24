from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from bulletin.models import ScheduledAlert
from church.models import EventPage
from church.queries import prague_today
from events.models import Event, Notification
from events.tests.helpers import TEST_SETTINGS, make_event, signup

from .utils import make_site_tree, publish


@override_settings(**TEST_SETTINGS)
class EventDeskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tree = make_site_tree()
        call_command("setup_church_roles", stdout=StringIO())
        call_command("setup_event_groups", stdout=StringIO())
        cls.editor = User.objects.create_user("editor")
        cls.editor.groups.add(Group.objects.get(name="Editors"))
        cls.reader = User.objects.create_user("reader")
        cls.reader.groups.add(Group.objects.get(name="Contact inbox"))
        cls.day = prague_today() + timedelta(days=20)

    def setUp(self):
        self.client.force_login(self.editor)

    def data(self, choices=(("I’m coming", 30),), **changes):
        rows = {"choices-TOTAL_FORMS": len(choices), "choices-INITIAL_FORMS": 0,
                "choices-MIN_NUM_FORMS": 0, "choices-MAX_NUM_FORMS": 50}
        for n, (label, places) in enumerate(choices):
            rows |= {f"choices-{n}-label": label, f"choices-{n}-capacity": places}
        return {"title": "Tea evening", "date": self.day.isoformat(), "start": "18:00", "end": "20:00",
                "location": "Maják Center", "summary": "Tea and cake.", "details": "null", "action": "publish", **rows, **changes}

    def create(self, **changes):
        response = self.client.post(reverse("event_desk_add"), self.data(**changes))
        self.assertRedirects(response, reverse("event_desk"))
        return EventPage.objects.get(title="Tea evening")

    def resubmit(self, page, **changes):
        url = reverse("event_desk_edit", args=[page.pk])
        shown = self.client.get(url)
        rows = {}
        for form in shown.context["choices"]:
            if form.instance.pk:
                rows |= {f"{form.prefix}-id": form.instance.pk, f"{form.prefix}-label": form.instance.label,
                         f"{form.prefix}-capacity": form.instance.capacity}
        if rows:
            rows["choices-INITIAL_FORMS"] = rows["choices-TOTAL_FORMS"] = shown.context["choices"].initial_form_count()
        return self.client.post(url, {**self.data(version=shown.context["form"]["version"].value()), **rows, **changes})

    def test_one_form_makes_the_page_and_the_signup(self):
        page = self.create(signup="on", remind="on")
        sheet = Event.objects.get(slug=page.signup_slug)
        self.assertTrue(page.live and sheet.is_published)
        self.assertEqual((page.date, page.time), (self.day, "18:00–20:00"))
        self.assertEqual((sheet.local_starts_at.hour, sheet.slots.get().capacity), (18, 30))
        plan = ScheduledAlert.objects.get()
        self.assertEqual((plan.event_page_id, plan.next_at.astimezone(sheet.local_starts_at.tzinfo).date()),
                         (page.pk, self.day - timedelta(days=1)))
        self.client.logout()
        self.assertContains(self.client.get(page.url), f"/signup/{sheet.slug}/")
        self.assertContains(self.client.get("/app/calendar/?month=" + self.day.strftime("%Y-%m")), "Tea evening")

    def test_event_without_signup_and_draft(self):
        page = self.create(action="draft", start="", end="")
        self.assertFalse(page.live)
        self.assertEqual((page.signup_slug, page.time), ("", "All day"))
        self.assertFalse(Event.objects.exists())

    def test_mistakes_save_nothing(self):
        past = (prague_today() - timedelta(days=1)).isoformat()
        for changes, text in (({"title": ""}, "required"), ({"date": past}, "already passed"),
                              ({"end": "17:00"}, "after the start"), ({"start": ""}, "Add a start time"),
                              ({"signup": "on", "choices": ()}, "at least one thing")):
            response = self.client.post(reverse("event_desk_add"), self.data(**changes))
            self.assertContains(response, text, status_code=400)
        self.assertFalse(EventPage.objects.filter(title="Tea evening").exists())

    def test_moving_an_event_moves_page_sheet_and_tells_people(self):
        page = self.create(signup="on")
        sheet = Event.objects.get()
        signup(sheet, sheet.slots.get())
        later = self.day + timedelta(days=3)
        self.assertEqual(self.resubmit(page, signup="on", date=later.isoformat()).status_code, 302)
        page.refresh_from_db()
        sheet.refresh_from_db()
        self.assertEqual((page.date, sheet.local_starts_at.date()), (later, later))
        self.assertEqual(sheet.slots.count(), 1)
        self.assertTrue(Notification.objects.filter(kind="event_changed").exists())

    def test_changes_made_by_someone_else_are_not_overwritten(self):
        page = self.create()
        response = self.resubmit(page, version="0:0", title="Mine")
        self.assertContains(response, "Someone else changed this event", status_code=400)

    def test_signup_with_people_cannot_be_switched_off(self):
        page = self.create(signup="on")
        sheet = Event.objects.get()
        signup(sheet, sheet.slots.get())
        self.assertContains(self.resubmit(page), "People have already signed up", status_code=400)
        sheet.refresh_from_db()
        self.assertTrue(sheet.is_published)

    def test_cancel_and_restore(self):
        page = self.create(signup="on")
        sheet = Event.objects.get()
        signup(sheet, sheet.slots.get())
        url = reverse("event_desk_cancel", args=[page.pk])
        self.assertContains(self.client.get(url), "Tea evening")
        self.client.post(url)
        sheet.refresh_from_db()
        self.assertTrue(sheet.is_canceled)
        self.assertTrue(Notification.objects.filter(kind="event_canceled").exists())
        for address in (page.url, "/week/", "/app/"):
            self.assertContains(self.client.get(address), "Canceled")
        self.assertNotContains(self.client.get(page.url), f'href="/signup/{sheet.slug}/"')
        self.client.post(url)
        self.assertFalse(EventPage.objects.get(pk=page.pk).canceled)

    def test_editors_see_numbers_and_organizers_see_names(self):
        page = self.create(signup="on")
        sheet = Event.objects.get()
        signup(sheet, sheet.slots.get(), name="Zuzana Secret")
        listing = self.client.get(reverse("event_desk"))
        self.assertContains(listing, "Tea evening")
        self.assertNotContains(listing, "Zuzana")
        names = reverse("event_desk_signups", args=[sheet.slug])
        self.assertNotContains(self.client.get(names, follow=True), "Zuzana")
        self.editor.groups.add(Group.objects.get(name="Event organizers"))
        self.assertContains(self.client.get(names), "Zuzana Secret")

    def test_other_volunteers_cannot_use_it(self):
        page = EventPage.objects.get(slug="carols")
        self.client.force_login(self.reader)
        for url in (reverse("event_desk"), reverse("event_desk_add"), reverse("event_desk_edit", args=[page.pk]),
                    reverse("event_desk_cancel", args=[page.pk])):
            self.assertNotEqual(self.client.get(url).status_code, 200, url)
            self.assertNotEqual(self.client.post(url, self.data()).status_code, 200)
        self.assertFalse(EventPage.objects.filter(title="Tea evening").exists())

    def test_start_screen_shows_only_what_someone_can_do(self):
        start = self.client.get("/admin/")
        for text in ("New event", "Friday newsletter", "Send an alert", "Carols by candlelight"):
            self.assertContains(start, text)
        self.client.force_login(self.reader)
        start = self.client.get("/admin/")
        self.assertNotContains(start, "Send an alert")
        self.assertNotContains(start, reverse("event_desk_add"))


@override_settings(**TEST_SETTINGS)
class SheetLinkTests(TestCase):
    """The page follows its signup sheet, however the sheet is changed."""

    def setUp(self):
        make_site_tree()
        self.page = EventPage.objects.get(slug="carols")
        self.sheet, self.slot = make_event(slug="christmas-volunteers", time_note="")

    def test_date_and_drafts_follow(self):
        publish(self.page)
        self.sheet.starts_at += timedelta(days=9)
        self.sheet.location = "Park"
        self.sheet.save()
        page = EventPage.objects.get(pk=self.page.pk)
        self.assertEqual((page.date, page.location), (self.sheet.local_starts_at.date(), "Park"))
        page.latest_revision.publish()
        self.assertEqual(EventPage.objects.get(pk=page.pk).date, self.sheet.local_starts_at.date())

    def test_closed_canceled_and_missing_sheets_have_no_button(self):
        button = 'href="/signup/christmas-volunteers/"'
        self.assertContains(self.client.get(self.page.url), button)
        Event.objects.update(registration_closes_at=timezone.now() - timedelta(hours=1))
        self.assertNotContains(self.client.get(self.page.url), button)
        Event.objects.update(registration_closes_at=None, status=Event.Status.CANCELED)
        self.assertContains(self.client.get(self.page.url), "Canceled")
        Event.objects.all().delete()
        self.assertNotContains(self.client.get(self.page.url), button)
