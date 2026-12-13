"""Custom signup questions, standalone forms, templates and organizer access/exports.
All data is synthetic; accounts have no usable password and sign in with force_login."""

import csv
import io
import uuid
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse

from events import privacy, services
from events.forms import MAX_QUESTIONS, TEXT_MAX_LENGTH, TEXTAREA_MAX_LENGTH, RegistrationForm
from events.models import Answer, Event, FormField, Registration

from .helpers import TEST_SETTINGS, make_event, signup

SETTINGS = dict(TEST_SETTINGS, STAGING=False)
SLOTS = [{"key": "main", "label": "Main", "full": False, "remaining": 5, "waitlist_enabled": True}]


def name(question):
    return f"q_{question.key.hex}"


def notice_token(event):
    """Signed token for the notice the form shows right now, as a fresh GET would issue."""
    event = Event.objects.get(pk=event.pk)
    return privacy.make_token(event, privacy.current_notice(event))


def base_data(slot_key="main", event=None, **extra):
    """Form data. Pass ``event`` for a public POST so it carries a current notice token."""
    data = {
        "slot": slot_key, "name": "Ann Example", "email": "ann@example.test", "phone": "", "notes": "",
        "consent": "on", "submission_key": str(uuid.uuid4()), "website": "",
    }
    if event is not None:
        data[privacy.TOKEN_FIELD] = notice_token(event)
    data.update(extra)
    return data


def add_questions(event, required=False):
    """One question of every kind, returned in position order."""
    specs = [
        ("Dietary needs", "text", ""),
        ("Anything else", "textarea", ""),
        ("T-shirt size", "select", "Small\nLarge\n"),
        ("Bringing a car", "checkbox", ""),
        ("Arrival date", "date", ""),
        ("Number of guests", "number", ""),
    ]
    return [
        FormField.objects.create(event=event, label=label, kind=kind, choices=choices, required=required,
                                 position=i, help_text=f"Help for {label}")
        for i, (label, kind, choices) in enumerate(specs)
    ]


def organizer(username):
    user = User.objects.create_user(username)  # no password: signs in with force_login only
    user.user_permissions.add(Permission.objects.get(codename="view_attendees"))
    return user


# ---------------------------------------------------------------- form


@override_settings(**SETTINGS)
class QuestionFormTests(TestCase):
    def setUp(self):
        self.event, self.slot = make_event(capacity=5)
        self.qs = add_questions(self.event)
        self.text, self.area, self.select, self.check, self.date, self.number = self.qs

    def form(self, questions=None, **answers):
        return RegistrationForm(base_data(**answers), slots=SLOTS, questions=self.qs if questions is None else questions)

    def test_every_kind_is_stringified(self):
        form = self.form(**{
            name(self.text): "  Vegetarian  ", name(self.area): "Line one\r\nLine two",
            name(self.select): "Large", name(self.check): "on", name(self.date): "2026-12-24",
            name(self.number): "2.50",
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.answers(), {
            str(self.text.key): "Vegetarian", str(self.area.key): "Line one\nLine two",
            str(self.select.key): "Large", str(self.check.key): "yes", str(self.date.key): "2026-12-24",
            str(self.number.key): "2.5",
        })

    def test_blank_optional_and_unchecked_are_included(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)
        answers = form.answers()
        self.assertEqual(set(answers), {str(q.key) for q in self.qs})
        self.assertEqual(answers[str(self.check.key)], "no")
        for q in (self.text, self.area, self.select, self.date, self.number):
            self.assertEqual(answers[str(q.key)], "")

    def test_required_questions(self):
        FormField.objects.filter(event=self.event).update(required=True)
        qs = list(self.event.questions.order_by("position"))
        form = self.form(questions=qs)
        self.assertFalse(form.is_valid())
        for q in qs:
            self.assertIn(name(q), form.errors)
        ok = self.form(questions=qs, **{
            name(self.text): "x", name(self.area): "y", name(self.select): "Small", name(self.check): "on",
            name(self.date): "2027-01-01", name(self.number): "0",
        })
        self.assertTrue(ok.is_valid(), ok.errors)
        self.assertEqual(ok.answers()[str(self.number.key)], "0")

    def test_bounds_and_invalid_values(self):
        bad = {
            name(self.text): "x" * (TEXT_MAX_LENGTH + 1),
            name(self.area): "x" * (TEXTAREA_MAX_LENGTH + 1),
            name(self.select): "Medium",
            name(self.date): "1800-01-01",
            name(self.number): "1e12",
        }
        form = self.form(**bad)
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), set(bad))
        for value in ("NaN", "Infinity", "abc", "-1000000001"):
            self.assertIn(name(self.number), self.form(**{name(self.number): value}).errors)
        for value in ("24.12.2026", "2026-02-30", "tomorrow", "2101-01-01"):
            self.assertIn(name(self.date), self.form(**{name(self.date): value}).errors)

    def test_negative_and_decimal_numbers(self):
        form = self.form(**{name(self.number): "-3.000"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.answers()[str(self.number.key)], "-3")

    def test_control_characters_removed_and_single_line(self):
        form = self.form(**{name(self.text): "a\x07b\nc", name(self.area): "x\x1by\n\nz"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.answers()[str(self.text.key)], "ab c")
        self.assertEqual(form.answers()[str(self.area.key)], "xy\n\nz")

    def test_inactive_empty_select_and_duplicates_skipped(self):
        self.text.is_active = False
        empty = FormField(event=self.event, label="Empty", kind="select", choices="\n \n")
        form = RegistrationForm(slots=SLOTS, questions=[self.text, empty, self.area, self.area])
        self.assertEqual([f.name for f in form.extra_questions], [name(self.area)])

    def test_unsaved_questions_for_admin_preview(self):
        questions = [
            FormField(label="Preview choice", kind="select", choices="Alpha\nBeta", required=True),
            FormField(label="Preview date", kind="date", help_text="Pick a day"),
        ]
        form = RegistrationForm(slots=SLOTS, questions=questions)
        html = "".join(str(f) for f in form.extra_questions)
        self.assertEqual([f.label for f in form.extra_questions], ["Preview choice", "Preview date"])
        self.assertIn("Alpha", html)
        self.assertIn('type="date"', html)
        self.assertEqual(form.extra_questions[1].help_text, "Pick a day")

    def test_question_count_is_limited(self):
        many = [FormField(label=f"Q{i}", kind="text") for i in range(MAX_QUESTIONS + 10)]
        self.assertEqual(len(RegistrationForm(slots=SLOTS, questions=many).extra_questions), MAX_QUESTIONS)


# ---------------------------------------------------------------- public views


@override_settings(**SETTINGS)
class SignupQuestionViewTests(TestCase):
    def setUp(self):
        self.event, self.slot = make_event(capacity=5)
        self.qs = add_questions(self.event)
        self.url = reverse("events:signup", args=[self.event.slug])

    def post(self, **extra):
        return self.client.post(self.url, base_data(slot_key=str(self.slot.key), event=self.event, **extra))

    def test_form_shows_questions(self):
        response = self.client.get(self.url)
        for q in self.qs:
            self.assertContains(response, q.label)
            self.assertContains(response, f"Help for {q.label}")
            self.assertContains(response, f'name="{name(q)}"')
        self.assertContains(response, "(optional)")
        self.assertContains(response, 'type="date"')
        self.assertContains(response, "example.test")

    def test_view_passes_all_answers_to_service(self):
        with mock.patch.object(services, "register", side_effect=services.RegistrationError("Stop")) as register:
            response = self.post(**{name(self.qs[0]): "Vegan", name(self.qs[2]): "Small"})
        self.assertEqual(response.status_code, 400)
        answers = register.call_args.kwargs["answers"]
        self.assertEqual(answers, {
            str(self.qs[0].key): "Vegan", str(self.qs[1].key): "", str(self.qs[2].key): "Small",
            str(self.qs[3].key): "no", str(self.qs[4].key): "", str(self.qs[5].key): "",
        })
        self.assertEqual(register.call_args.kwargs["notice_version"], privacy.current_notice(self.event).version)

    def test_answers_are_snapshotted(self):
        response = self.post(**{
            name(self.qs[0]): "Vegan", name(self.qs[2]): "Large", name(self.qs[3]): "on",
            name(self.qs[4]): "2027-03-01", name(self.qs[5]): "4",
        })
        self.assertEqual(response.status_code, 302)
        reg = Registration.objects.get()
        stored = {a.field_key: a for a in reg.answers.all()}
        self.assertEqual(stored[self.qs[0].key].value, "Vegan")
        self.assertEqual(stored[self.qs[0].key].label, "Dietary needs")
        self.assertEqual(stored[self.qs[0].key].kind, "text")
        self.assertEqual(stored[self.qs[2].key].value, "Large")
        self.assertEqual(stored[self.qs[3].key].value, "yes")
        self.assertEqual(stored[self.qs[4].key].value, "2027-03-01")
        self.assertEqual(stored[self.qs[5].key].value, "4")
        # Later edits to the questions never rewrite what was submitted.
        FormField.objects.filter(pk=self.qs[0].pk).update(label="Allergies")
        self.qs[2].delete()
        stored = {a.field_key: a for a in reg.answers.all()}
        self.assertEqual(stored[self.qs[0].key].label, "Dietary needs")
        self.assertEqual(stored[self.qs[2].key].value, "Large")

    def test_invalid_answer_rejected_without_registration(self):
        response = self.post(**{name(self.qs[2]): "=HYPERLINK()"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Registration.objects.exists())
        # Rejected by the answer validation itself, not by a missing or stale notice token.
        self.assertEqual(set(response.context["form"].errors), {name(self.qs[2])})
        self.assertNotContains(response, privacy.STALE_MESSAGE, status_code=400)

    def test_inactive_question_not_shown_or_required(self):
        FormField.objects.filter(pk=self.qs[0].pk).update(is_active=False, required=True)
        self.assertNotContains(self.client.get(self.url), name(self.qs[0]))
        self.assertEqual(self.post().status_code, 302)

    def test_public_pages_never_show_answers(self):
        self.post(**{name(self.qs[0]): "Secret allergy"})
        self.assertNotContains(self.client.get(self.url), "Secret allergy")
        data = self.client.get(reverse("events:availability", args=[self.event.slug]))
        self.assertNotContains(data, "Secret allergy")
        self.assertNotContains(data, "ann@example.test")
        self.assertNotContains(data, "Dietary needs")

    def test_event_without_questions_unchanged(self):
        event, slot = make_event(slug="plain", capacity=2)
        url = reverse("events:signup", args=[event.slug])
        self.assertNotContains(self.client.get(url), "signup__questions")
        response = self.client.post(url, base_data(slot_key=str(slot.key), event=event))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Answer.objects.exists())


@override_settings(**SETTINGS)
class StandaloneAndTemplateTests(TestCase):
    def test_standalone_form_has_no_calendar(self):
        event, slot = make_event(slug="survey", capacity=50, standalone=True)
        url = reverse("events:signup", args=[event.slug])
        response = self.client.get(url)
        self.assertContains(response, "Responses close")
        self.assertNotContains(response, "calendar.ics")
        self.assertNotContains(response, "calendar.google.com")
        self.assertContains(response, f'type="hidden" name="slot" value="{slot.key}"')
        self.assertNotContains(response, 'type="radio"')
        self.assertEqual(self.client.get(reverse("events:calendar", args=[event.slug])).status_code, 404)
        response = self.client.post(url, base_data(slot_key=str(slot.key), event=event), follow=True)
        self.assertEqual(Registration.objects.count(), 1)
        self.assertNotContains(response, "calendar.google.com")

    def test_regular_event_keeps_calendar(self):
        event, _ = make_event()
        self.assertContains(self.client.get(reverse("events:signup", args=[event.slug])), "calendar.ics")
        self.assertEqual(self.client.get(reverse("events:calendar", args=[event.slug])).status_code, 200)

    def test_templates_are_never_public_or_listed(self):
        event, slot = make_event(slug="template", is_template=True)
        for route in ("signup", "calendar", "availability"):
            self.assertEqual(self.client.get(reverse(f"events:{route}", args=[event.slug])).status_code, 404)
        self.client.post(reverse("events:signup", args=[event.slug]), base_data(slot_key=str(slot.key), event=event))
        self.assertFalse(Registration.objects.exists())
        admin = User.objects.create_superuser("root", "root@example.test")
        self.client.force_login(admin)
        listing = self.client.get(reverse("events:organizer_events"))
        self.assertNotIn(event, list(listing.context["events"]))
        self.assertEqual(self.client.get(reverse("events:organizer_event", args=[event.slug])).status_code, 404)
        self.assertEqual(self.client.get(
            reverse("events:organizer_export", args=[event.slug, "csv"])).status_code, 404)


@override_settings(**dict(TEST_SETTINGS, STAGING=True))
class StagingPublicSignupTests(TestCase):
    def setUp(self):
        from church.tests.utils import make_site_tree

        make_site_tree()
        self.event, self.slot = make_event(capacity=5)
        self.question = FormField.objects.create(event=self.event, label="Team", kind="text", position=0)
        self.url = reverse("events:signup", args=[self.event.slug])

    def test_anonymous_can_sign_up_with_synthetic_address(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'name="email"')
        self.assertContains(response, "name@example.test")
        bad = self.client.post(self.url, base_data(slot_key=str(self.slot.key), event=self.event,
                                                   email="person@example.invalid"))
        self.assertEqual(bad.status_code, 400)
        self.assertContains(bad, "@example.test", status_code=400)
        self.assertFalse(Registration.objects.exists())
        self.assertIn("email", bad.context["form"].errors)  # the address check ran, not a stale-notice rejection
        self.assertNotContains(bad, privacy.STALE_MESSAGE, status_code=400)
        ok = self.client.post(self.url, base_data(slot_key=str(self.slot.key), event=self.event,
                                                  **{name(self.question): "Blue"}))
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(Registration.objects.get().answers.get().value, "Blue")


# ---------------------------------------------------------------- organizers


@override_settings(**SETTINGS)
class OrganizerAnswerTests(TestCase):
    def setUp(self):
        self.event, self.slot = make_event(capacity=5)
        self.diet = FormField.objects.create(event=self.event, label="=Diet", kind="text", position=1)
        self.size = FormField.objects.create(event=self.event, label="Size", kind="select",
                                             choices="S\nM", position=0)
        self.old = FormField.objects.create(event=self.event, label="Old question", kind="number", position=2)
        self.ann = signup(self.event, self.slot, name="Ann", email="ann@example.test").registration
        self.bob = signup(self.event, self.slot, name="Bob", email="bob@example.test").registration
        Answer.objects.filter(registration__in=[self.ann, self.bob]).delete()  # set exact rows below
        self.answer(self.ann, self.diet, "@SUM(A1)")
        self.answer(self.ann, self.size, "M")
        self.answer(self.ann, self.old, "-5")
        self.answer(self.bob, self.diet, "None")
        self.old.delete()  # removed later; its history must still export
        FormField.objects.filter(pk=self.size.pk).update(label="Shirt size")  # renamed, same key
        self.user = organizer("org")
        self.client.force_login(self.user)

    def answer(self, reg, question, value):
        Answer.objects.create(registration=reg, field_key=question.key, label=question.label,
                              kind=question.kind, value=value)

    def test_detail_shows_answer_columns(self):
        response = self.client.get(reverse("events:organizer_event", args=[self.event.slug]))
        self.assertEqual(response.context["question_headers"], ["Shirt size", "=Diet", "Old question (removed)"])
        regs = {r.name: r.answer_cells for r in response.context["registrations"]}
        self.assertEqual(regs["Ann"], ["M", "@SUM(A1)", "-5"])
        self.assertEqual(regs["Bob"], ["", "None", ""])
        self.assertContains(response, "Old question (removed)")

    def csv_rows(self):
        response = self.client.get(reverse("events:organizer_export", args=[self.event.slug, "csv"]))
        self.assertEqual(response.status_code, 200)
        return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))

    def test_csv_dynamic_headers_and_escaping(self):
        rows = self.csv_rows()
        header = rows[0]
        self.assertEqual(header[0], "Slot")
        self.assertEqual(header[-3:], ["Shirt size", "'=Diet", "Old question (removed)"])
        by_name = {row[2]: row for row in rows[1:]}
        self.assertEqual(by_name["Ann"][-3:], ["M", "'@SUM(A1)", "'-5"])
        self.assertEqual(by_name["Bob"][-3:], ["", "None", ""])
        self.assertTrue(all(len(row) == len(header) for row in rows))

    def test_xlsx_dynamic_headers_and_escaping(self):
        from openpyxl import load_workbook

        response = self.client.get(reverse("events:organizer_export", args=[self.event.slug, "xlsx"]))
        ws = load_workbook(io.BytesIO(response.content)).active
        rows = [[c.value or "" for c in row] for row in ws.iter_rows()]
        self.assertEqual(rows[0][-3:], ["Shirt size", "'=Diet", "Old question (removed)"])
        ann = next(r for r in rows if r[2] == "Ann")
        self.assertEqual(ann[-3:], ["M", "'@SUM(A1)", "'-5"])
        self.assertTrue(all(c.data_type == "s" for row in ws.iter_rows() for c in row if c.value))

    def test_control_characters_cannot_hide_formula(self):
        Answer.objects.filter(registration=self.bob, field_key=self.diet.key).update(value="\x01=cmd()")
        bob = next(r for r in self.csv_rows() if r[2] == "Bob")
        self.assertEqual(bob[-2], "'=cmd()")
        from openpyxl import load_workbook

        response = self.client.get(reverse("events:organizer_export", args=[self.event.slug, "xlsx"]))
        self.assertEqual(response.status_code, 200)
        ws = load_workbook(io.BytesIO(response.content)).active
        self.assertIn("'=cmd()", [c.value for row in ws.iter_rows() for c in row])


@override_settings(**SETTINGS)
class OrganizerRestrictionTests(TestCase):
    def setUp(self):
        self.private, slot = make_event(slug="private", capacity=5)
        signup(self.private, slot, name="Private Person", email="p@example.test")
        self.shared, _ = make_event(slug="shared")
        self.assigned = organizer("assigned")
        self.helper = organizer("helper")
        self.other = organizer("other")
        self.private.organizers.add(self.assigned, self.helper)

    def urls(self, event):
        return [reverse("events:organizer_event", args=[event.slug])] + [
            reverse("events:organizer_export", args=[event.slug, fmt]) for fmt in ("csv", "xlsx")
        ]

    def listed(self, user):
        self.client.force_login(user)
        return list(self.client.get(reverse("events:organizer_events")).context["events"])

    def test_assigned_organizers_only(self):
        self.assertIn(self.private, self.listed(self.assigned))
        for url in self.urls(self.private):
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertNotIn(self.private, self.listed(self.other))
        self.assertIn(self.shared, self.listed(self.other))
        for url in self.urls(self.private):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 404)
            self.assertNotContains(response, "Private Person", status_code=404)
        for url in self.urls(self.shared):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_superuser_sees_assigned_events(self):
        admin = User.objects.create_superuser("root", "root@example.test")
        self.assertFalse(admin.has_usable_password())
        self.assertIn(self.private, self.listed(admin))
        for url in self.urls(self.private):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_assignment_without_permission_is_not_enough(self):
        plain = User.objects.create_user("plain")
        self.private.organizers.add(plain)
        self.client.force_login(plain)
        for url in self.urls(self.private):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_counts_not_multiplied_by_assignments(self):
        events = {e.slug: e for e in self.listed(self.assigned)}
        self.assertEqual(events["private"].confirmed, 1)
        self.assertEqual(len([e for e in events.values() if e.slug == "private"]), 1)

    def test_anonymous_redirected(self):
        for url in self.urls(self.private):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn("login", response["Location"])
