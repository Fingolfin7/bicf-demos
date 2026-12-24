"""Signup sheet builder in the Wagtail admin. Synthetic data only; accounts have unusable passwords."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from events.models import Event, FormField, Notification, Registration, Slot
from events.wagtail_hooks import SignupSheetsMenuItem

from .helpers import PRAGUE, TEST_SETTINGS, make_event, signup

User = get_user_model()
START = timezone.now().replace(second=0, microsecond=0) + timedelta(days=10)
INDEX = reverse("signup_sheets_index")
ADD = reverse("signup_sheets_add")


def account(username, *perms):
    user = User.objects.create_user(username)
    assert not user.has_usable_password()
    for perm in perms:
        app_label, codename = perm.split(".")
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return user


def slot_row(label, capacity=3, position=0, **extra):
    return {"label": label, "note": "", "capacity": capacity, "waitlist_enabled": True,
            "is_active": True, "position": position, **extra}


def existing_row(slot, **changes):
    return {"id": slot.pk, "label": slot.label, "note": slot.note, "capacity": slot.capacity,
            "waitlist_enabled": slot.waitlist_enabled, "is_active": slot.is_active,
            "position": slot.position, **changes}


def sheet_data(*, slots=(), questions=(), starts_at=START, action="save", **fields):
    data = {"title": "Garden day", "slug": "garden-day", "status": "scheduled",
            "starts_at": starts_at.astimezone(PRAGUE).strftime("%Y-%m-%dT%H:%M"), "ends_at": "",
            "registration_closes_at": "", "time_note": "", "location": "Maják Center",
            "intro": "Help in the garden", "summary": "", "description": "", "action": action}
    data.update(fields)
    for prefix, rows in (("slots", slots), ("questions", questions)):
        data.update({f"{prefix}-TOTAL_FORMS": str(len(rows)),
                     f"{prefix}-INITIAL_FORMS": str(sum(1 for r in rows if "id" in r)),
                     f"{prefix}-MIN_NUM_FORMS": "0", f"{prefix}-MAX_NUM_FORMS": "100"})
        for i, row in enumerate(rows):
            for key, value in row.items():
                if value is True:
                    data[f"{prefix}-{i}-{key}"] = "on"
                elif value is not False:
                    data[f"{prefix}-{i}-{key}"] = str(value)
    return {k: v for k, v in data.items() if v is not None}


def edit_data(event, slots, **fields):
    defaults = dict(title=event.title, slug=event.slug, starts_at=event.starts_at,
                    location=event.location, intro=event.intro, summary=event.summary)
    return sheet_data(slots=slots, **(defaults | fields))


@override_settings(**TEST_SETTINGS)
class AccessTests(TestCase):
    def test_anonymous_redirected_to_login(self):
        response = self.client.get(INDEX)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_admin_access_alone_is_denied(self):
        user = account("viewer", "wagtailadmin.access_admin")
        self.client.force_login(user)
        self.assertEqual(self.client.get(INDEX).status_code, 403)
        self.assertEqual(self.client.post(ADD, sheet_data(slots=[slot_row("Digging")])).status_code, 403)
        self.assertFalse(Event.objects.exists())
        request = RequestFactory().get("/admin/")
        request.user = user
        self.assertFalse(SignupSheetsMenuItem("Signup sheets", INDEX).is_shown(request))

    def test_event_permission_without_admin_access_is_denied(self):
        self.client.force_login(account("outsider", "events.change_event"))
        self.assertNotEqual(self.client.get(INDEX).status_code, 200)
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging")]))
        self.assertFalse(Event.objects.exists())

    def test_organizers_and_superusers_allowed(self):
        users = [
            account("events", "wagtailadmin.access_admin", "events.change_event"),
            account("groups", "wagtailadmin.access_admin", "church.change_group"),
            User.objects.create_superuser("root", "root@example.test"),
        ]
        for user in users:
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(INDEX)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response["Cache-Control"])
                request = RequestFactory().get("/admin/")
                request.user = user
                self.assertTrue(SignupSheetsMenuItem("Signup sheets", INDEX).is_shown(request))


class BuilderTestCase(TestCase):
    def setUp(self):
        self.user = account("organizer", "wagtailadmin.access_admin", "events.change_event")
        self.client.force_login(self.user)


@override_settings(**TEST_SETTINGS)
class CreateTests(BuilderTestCase):
    def test_create_draft_with_slots_and_questions(self):
        data = sheet_data(
            slots=[slot_row("Digging", 4, 0), slot_row("Watering", 2, 1)],
            questions=[{"label": "T-shirt size", "kind": "select", "choices": "S\nM\nL", "help_text": "",
                        "required": True, "is_active": True, "position": 0}],
        )
        response = self.client.post(ADD, data)
        event = Event.objects.get(slug="garden-day")
        self.assertRedirects(response, reverse("signup_sheets_edit", args=[event.pk]), fetch_redirect_response=False)
        self.assertFalse(event.is_published)
        self.assertEqual(event.starts_at, START)
        self.assertEqual(list(event.slots.values_list("label", "capacity")), [("Digging", 4), ("Watering", 2)])
        self.assertEqual(len({s.key for s in event.slots.all()}), 2)
        question = event.questions.get()
        self.assertEqual((question.label, question.kind, question.required), ("T-shirt size", "select", True))
        self.assertEqual(self.client.get(reverse("signup_sheets_edit", args=[event.pk])).status_code, 200)

    def test_publish_and_unpublish(self):
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging")], action="publish"))
        event = Event.objects.get(slug="garden-day")
        self.assertTrue(event.is_published)
        slot = event.slots.get()
        self.client.post(reverse("signup_sheets_edit", args=[event.pk]),
                         edit_data(event, [existing_row(slot)], action="unpublish"))
        event.refresh_from_db()
        self.assertFalse(event.is_published)

    def test_template_is_never_published(self):
        response = self.client.post(ADD, sheet_data(slots=[slot_row("Digging")], is_template="on", action="publish"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Event.objects.exists())
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging")], is_template="on"))
        event = Event.objects.get()
        self.assertTrue(event.is_template)
        self.assertFalse(event.is_published)

    def test_tampered_flags_are_ignored(self):
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging", key="00000000-0000-0000-0000-000000000001")],
                                         is_published="on", change_version="9"))
        event = Event.objects.get()
        self.assertFalse(event.is_published)
        self.assertEqual(event.change_version, 0)
        self.assertNotEqual(str(event.slots.get().key), "00000000-0000-0000-0000-000000000001")

    def test_invalid_sheets_are_not_saved(self):
        for label, data in [
            ("reserved slug", sheet_data(slots=[slot_row("Digging")], slug="cancel")),
            ("no slots", sheet_data()),
            ("only inactive slots", sheet_data(slots=[slot_row("Digging", is_active=False)])),
            ("closes after start", sheet_data(slots=[slot_row("Digging")], registration_closes_at=(
                START + timedelta(days=1)).astimezone(PRAGUE).strftime("%Y-%m-%dT%H:%M"))),
        ]:
            with self.subTest(label):
                response = self.client.post(ADD, data)
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, "Nothing was saved", status_code=400)
                self.assertFalse(Event.objects.exists())

    def test_web_address_is_made_from_the_title(self):
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging")], slug=""))
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging")], slug=""))
        self.client.post(ADD, sheet_data(slots=[slot_row("Digging")], slug="", title="Příprava jídla"))
        self.assertEqual(sorted(Event.objects.values_list("slug", flat=True)),
                         ["garden-day", "garden-day-2", "priprava-jidla"])

    def test_the_short_form_asks_for_the_essentials_first(self):
        html = self.client.get(ADD).content.decode()
        more = html.index("<summary>More options</summary>")
        for name in ("title", "standalone", "starts_at", "location", "slots-0-label", "slots-0-capacity"):
            self.assertLess(html.index(f'name="{name}"'), more, name)
        for name in ("slug", "status", "is_template", "is_sample", "sensitive"):
            self.assertGreater(html.index(f'name="{name}"'), more, name)
        self.assertNotIn('desk-more" open', html)

    def test_errors_are_listed_with_links_and_open_hidden_fields(self):
        response = self.client.post(ADD, sheet_data(slots=[slot_row("", 3)], slug="cancel", title=""))
        for text in ('href="#id_title"', 'href="#id_slug"', 'href="#id_slots-0-label"', 'desk-more" open', "data-unsaved"):
            self.assertContains(response, text, status_code=400)

    def test_preview_before_saving(self):
        data = sheet_data(
            slots=[slot_row("Watering", 2)], action="preview",
            questions=[{"label": "Bring gloves?", "kind": "checkbox", "choices": "", "help_text": "",
                        "is_active": True, "position": 0}],
        )
        response = self.client.post(ADD, data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Preview only")
        self.assertContains(response, "Watering – 2 places left")
        self.assertContains(response, "Bring gloves?")
        self.assertContains(response, "disabled")
        self.assertFalse(Event.objects.exists())
        self.assertFalse(Slot.objects.exists())


@override_settings(**TEST_SETTINGS)
class EditWithRegistrationsTests(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.event, self.slot = make_event(capacity=2, starts_at=START)
        signup(self.event, self.slot, email="p1@example.test", name="Private Person")
        signup(self.event, self.slot, email="p2@example.test", name="Second Person")
        self.url = reverse("signup_sheets_edit", args=[self.event.pk])

    def changed_notices(self):
        return Notification.objects.filter(kind=Notification.Kind.EVENT_CHANGED).count()

    def test_edit_page_hides_registrations(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Private Person")
        self.assertNotContains(response, "p1@example.test")
        preview = self.client.get(reverse("signup_sheets_preview", args=[self.event.pk]))
        self.assertContains(preview, "Dessert")
        self.assertNotContains(preview, "p1@example.test")

    def test_capacity_cannot_drop_below_held_places(self):
        response = self.client.post(self.url, edit_data(self.event, [existing_row(self.slot, capacity=1)]))
        self.assertContains(response, "already taken", status_code=400)
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.capacity, 2)

    def test_slot_with_registrations_cannot_be_deleted(self):
        spare = Slot.objects.create(event=self.event, label="Salad", capacity=3, position=1)
        response = self.client.post(self.url, edit_data(
            self.event, [existing_row(self.slot, DELETE=True), existing_row(spare)]))
        self.assertContains(response, "cannot be removed", status_code=400)
        self.assertTrue(Slot.objects.filter(pk=self.slot.pk).exists())

    def test_empty_slot_can_be_deleted_and_slots_reordered(self):
        spare = Slot.objects.create(event=self.event, label="Salad", capacity=3, position=1)
        extra = Slot.objects.create(event=self.event, label="Drinks", capacity=3, position=2)
        response = self.client.post(self.url, edit_data(self.event, [
            existing_row(self.slot, position=1), existing_row(spare, DELETE=True), existing_row(extra, position=0),
            slot_row("Bread", 5, 2),
        ]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Slot.objects.filter(pk=spare.pk).exists())
        self.assertEqual([s.label for s in self.event.slots.order_by("position")], ["Drinks", "Dessert", "Bread"])
        self.assertEqual(self.event.registrations.filter(slot=self.slot).count(), 2)

    def test_slug_cannot_change(self):
        response = self.client.post(self.url, edit_data(self.event, [existing_row(self.slot)]) | {"slug": "moved"})
        self.assertEqual(response.status_code, 302)
        self.event.refresh_from_db()
        self.assertEqual(self.event.slug, "potluck")

    def test_slot_from_another_sheet_is_rejected(self):
        _, foreign = make_event(slug="other", starts_at=START)
        response = self.client.post(self.url, edit_data(self.event, [existing_row(foreign, label="Hijacked")]))
        self.assertEqual(response.status_code, 400)
        foreign.refresh_from_db()
        self.assertEqual((foreign.label, foreign.event.slug), ("Dessert", "other"))

    def test_material_change_queues_notices_and_plain_save_does_not(self):
        self.client.post(self.url, edit_data(self.event, [existing_row(self.slot, note="Bring a spoon")]))
        self.assertEqual(self.changed_notices(), 0)
        self.client.post(self.url, edit_data(self.event, [existing_row(self.slot)], location="Church hall"))
        self.assertEqual(self.changed_notices(), 2)
        self.event.refresh_from_db()
        self.assertEqual(self.event.change_version, 1)

    def test_capacity_increase_offers_place_to_waitlist(self):
        waiting = signup(self.event, self.slot, email="p3@example.test").registration
        self.assertEqual(waiting.status, Registration.Status.WAITLISTED)
        self.client.post(self.url, edit_data(self.event, [existing_row(self.slot, capacity=3)]))
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Registration.Status.OFFERED)

    def test_sheet_with_signups_cannot_become_template(self):
        response = self.client.post(self.url, edit_data(self.event, [existing_row(self.slot)], is_template="on"))
        self.assertEqual(response.status_code, 400)
        self.event.refresh_from_db()
        self.assertFalse(self.event.is_template)
        self.assertTrue(self.event.is_published)


@override_settings(**TEST_SETTINGS)
class DuplicateTests(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.source, self.slot = make_event(capacity=2, starts_at=START, is_sample=True,
                                            registration_closes_at=START - timedelta(days=1))
        self.question = FormField.objects.create(event=self.source, label="Allergies", kind="text", position=0)
        signup(self.source, self.slot, email="p1@example.test")
        self.url = reverse("signup_sheets_duplicate", args=[self.source.pk])

    def post(self, **fields):
        new_start = START + timedelta(days=7)
        data = {"title": "Potluck again", "slug": "potluck-again",
                "starts_at": new_start.astimezone(PRAGUE).strftime("%Y-%m-%dT%H:%M")}
        data.update(fields)
        return self.client.post(self.url, data)

    def test_duplicate_copies_definitions_with_new_keys(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        response = self.post()
        copy = Event.objects.get(slug="potluck-again")
        self.assertRedirects(response, reverse("signup_sheets_edit", args=[copy.pk]), fetch_redirect_response=False)
        self.assertFalse(copy.is_published)
        self.assertTrue(copy.is_sample)
        self.assertEqual(copy.starts_at, START + timedelta(days=7))
        self.assertEqual(copy.registration_closes_at, START + timedelta(days=6))
        new_slot, new_question = copy.slots.get(), copy.questions.get()
        self.assertEqual((new_slot.label, new_slot.capacity), ("Dessert", 2))
        self.assertNotEqual(new_slot.key, self.slot.key)
        self.assertEqual(new_question.label, "Allergies")
        self.assertNotEqual(new_question.key, self.question.key)
        self.assertFalse(copy.registrations.exists())
        self.assertEqual(self.source.registrations.count(), 1)
        self.assertEqual(self.source.slots.get().key, self.slot.key)

    def test_duplicate_as_template_is_unpublished(self):
        self.post(as_template="on")
        copy = Event.objects.get(slug="potluck-again")
        self.assertTrue(copy.is_template)
        self.assertFalse(copy.is_published)

    def test_duplicate_never_overwrites_existing_sheet(self):
        response = self.post(slug="potluck", title="Overwrite attempt")
        self.assertEqual(response.status_code, 400)
        self.source.refresh_from_db()
        self.assertEqual(self.source.title, "Potluck")
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(self.post(slug="offer").status_code, 400)

    def test_denied_without_permission(self):
        self.client.force_login(account("viewer", "wagtailadmin.access_admin"))
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(Event.objects.count(), 1)
