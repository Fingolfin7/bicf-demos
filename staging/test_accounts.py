import secrets
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from . import accounts
from .models import PendingRequest

User = get_user_model()
CHANGELIST = "/staff/staging/pendingrequest/"


def secret():
    """Fresh throwaway password for each account in a test."""
    return "t-" + secrets.token_urlsafe(18)


@override_settings(STAGING=True, PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AccountTestCase(TestCase):
    def setUp(self):
        cache.clear()

    def sign_in(self, identifier, password, next_url=None, client=None):
        data = {"username": identifier, "password": password}
        if next_url is not None:
            data["next"] = next_url
        return (client or self.client).post("/review/", data)

    def request_access(self, email, password, confirm=None):
        return self.client.post("/request-access/", {
            "email": email, "password1": password, "password2": confirm or password})

    def roles(self):
        call_command("setup_church_roles", stdout=StringIO())
        call_command("setup_event_groups", stdout=StringIO())


class SignInTests(AccountTestCase):
    def test_page_offers_email_sign_in_requests_and_approvals(self):
        response = self.client.get("/review/")
        self.assertContains(response, 'id="id_username"')
        self.assertContains(response, 'id="id_password"')
        self.assertContains(response, ">Email</label>")
        self.assertContains(response, 'href="/request-access/"')
        self.assertContains(response, 'href="/staff/staging/pendingrequest/"')
        self.assertContains(response, "Account requests")

    def test_email_sign_in_is_case_insensitive_and_lands_by_role(self):
        self.roles()
        cases = [("Editors", "/admin/"), ("Event organizers", "/organizer/events/"), (None, "/")]
        for index, (group, destination) in enumerate(cases):
            password = secret()
            user = User.objects.create_user(f"person{index}", f"person{index}@example.test", password)
            if group:
                user.groups.add(Group.objects.get(name=group))
            client = Client()
            response = self.sign_in(f"  Person{index}@Example.TEST ", password, client=client)
            self.assertRedirects(response, destination, fetch_redirect_response=False)
            self.assertEqual(int(client.session["_auth_user_id"]), user.pk)

    def test_superuser_lands_in_wagtail_admin(self):
        password = secret()
        User.objects.create_superuser("chief", "chief@example.test", password)
        self.assertRedirects(self.sign_in("chief@example.test", password), "/admin/", fetch_redirect_response=False)

    def test_legacy_username_still_works(self):
        password = secret()
        user = User.objects.create_superuser("admin", "", password)
        response = self.sign_in("admin", password)
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_safe_next_is_respected_and_unsafe_or_looping_next_ignored(self):
        password = secret()
        User.objects.create_user("viewer", "viewer@example.test", password)
        expected = {"/contact/?x=1": "/contact/?x=1", "https://evil.example/": "/", "//evil.example/": "/",
                    "/review/": "/", "/review/?next=/review/": "/", "/request-access/": "/", "/logout/": "/"}
        for next_url, destination in expected.items():
            response = self.sign_in("viewer@example.test", password, next_url, client=Client())
            self.assertRedirects(response, destination, fetch_redirect_response=False, msg_prefix=next_url)

    def test_duplicate_emails_never_pick_an_account(self):
        first, second = secret(), secret()
        User.objects.create_user("first", "shared@example.test", first)
        User.objects.create_user("second", "SHARED@example.test", second)
        for password in (first, second):
            response = self.sign_in("shared@example.test", password)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "didn&#x27;t match an active account")
            self.assertNotIn("_auth_user_id", self.client.session)
        self.assertRedirects(self.sign_in("second", second), "/", fetch_redirect_response=False)

    def test_email_colliding_with_another_username_is_refused(self):
        legacy, other = secret(), secret()
        User.objects.create_user("clash@example.test", "", legacy)
        User.objects.create_user("someone", "clash@example.test", other)
        for password in (legacy, other):
            self.assertEqual(self.sign_in("clash@example.test", password).status_code, 200)
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_wrong_password_and_inactive_accounts_get_the_same_message(self):
        password = secret()
        User.objects.create_user("idle", "idle@example.test", password, is_active=False)
        User.objects.create_user("live", "live@example.test", secret())
        for identifier in ("idle@example.test", "live@example.test", "nobody@example.test"):
            response = self.sign_in(identifier, password)
            self.assertContains(response, "New accounts can sign in once an administrator approves them.")
            self.assertNotIn("_auth_user_id", self.client.session)


class RequestAccessTests(AccountTestCase):
    def test_request_creates_inactive_unprivileged_account(self):
        password = secret()
        self.assertContains(self.client.get("/request-access/"), "Request access")
        response = self.request_access("  New.Person@Example.TEST ", password)
        self.assertRedirects(response, "/request-access/?sent=1", fetch_redirect_response=False)
        user = User.objects.get()
        self.assertEqual((user.username, user.email), ("new.person@example.test",) * 2)
        self.assertFalse(user.is_active or user.is_staff or user.is_superuser)
        self.assertFalse(user.groups.exists() or user.user_permissions.exists())
        self.assertNotEqual(user.password, password)
        self.assertTrue(user.check_password(password))
        self.assertTrue(PendingRequest.objects.filter(user=user).exists())
        self.assertContains(self.client.get(response["Location"]), "your request is in")
        self.assertEqual(self.sign_in("new.person@example.test", password).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_no_role_can_be_chosen(self):
        password = secret()
        self.client.post("/request-access/", {"email": "pick@example.test", "password1": password,
                                              "password2": password, "role": "Editors", "is_staff": "on",
                                              "groups": "1"})
        user = User.objects.get(email="pick@example.test")
        self.assertFalse(user.is_active or user.is_staff or user.groups.exists())

    def test_duplicates_look_identical_and_leave_existing_accounts_alone(self):
        original = secret()
        existing = User.objects.create_user("owner", "owner@example.test", original)
        before = User.objects.get(pk=existing.pk).password
        new = self.request_access("someone@example.test", secret())
        reference = PendingRequest.objects.get().reference
        self.assertContains(self.client.get(new["Location"]), reference)
        for email in ("OWNER@example.test", "owner@example.test", "someone@example.test"):
            response = self.request_access(email, secret())
            self.assertEqual((response.status_code, response["Location"]), (new.status_code, new["Location"]))
            self.assertNotContains(self.client.get(response["Location"]), reference)
        existing.refresh_from_db()
        self.assertEqual(existing.password, before)
        self.assertTrue(existing.is_active)
        self.assertEqual(User.objects.count(), 2)
        self.assertEqual(PendingRequest.objects.count(), 1)

    def test_race_on_same_address_is_harmless(self):
        password = secret()
        winner = User.objects.create_user("race@example.test", "race@example.test", password)
        with patch.object(accounts, "_account_exists", return_value=False):
            response = self.request_access("race@example.test", secret())
        self.assertRedirects(response, "/request-access/?sent=1", fetch_redirect_response=False)
        winner.refresh_from_db()
        self.assertTrue(winner.check_password(password))
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(PendingRequest.objects.exists())

    def test_validation_and_confirmation(self):
        good = secret()
        cases = [("bad-address", good, good, "valid email"),
                 ("a@example.test", good, good + "x", "don&#x27;t match"),
                 ("b@example.test", "12345678", "12345678", "entirely numeric"),
                 ("c@example.test", "password", "password", "too common"),
                 ("d@example.test", "short", "short", "too short"),
                 ("e'o@example.test", good, good, "only letters")]
        for email, p1, p2, message in cases:
            response = self.request_access(email, p1, p2)
            self.assertContains(response, message, msg_prefix=email)
        self.assertFalse(User.objects.exists())

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        password = secret()
        response = client.post("/request-access/", {"email": "x@example.test", "password1": password,
                                                     "password2": password})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.exists())

    def test_public_under_gate_and_rate_limited(self):
        self.assertEqual(self.client.get("/request-access/").status_code, 200)
        statuses = [self.request_access(f"n{i}@example.test", secret()).status_code for i in range(12)]
        self.assertEqual(statuses[:10], [302] * 10)
        self.assertEqual(statuses[10:], [429, 429])
        self.assertEqual(User.objects.count(), 10)


class ApprovalTests(AccountTestCase):
    def setUp(self):
        super().setUp()
        self.roles()
        self.admin = User.objects.create_superuser("root", "root@example.test", secret())
        self.password = secret()
        self.request_access("volunteer@example.test", self.password)
        self.pending = PendingRequest.objects.get()
        self.client.force_login(self.admin)

    def act(self, action, ids, **extra):
        return self.client.post(CHANGELIST, {"action": action, "_selected_action": ids, **extra})

    def approve(self, action="approve_editor", **extra):
        return self.act(action, [self.pending.pk], confirm="yes", identity_checked="yes", **extra)

    def test_changelist_explains_identity_check(self):
        response = self.client.get(CHANGELIST)
        self.assertContains(response, "volunteer@example.test")
        self.assertContains(response, "Check identity before approving")
        self.assertContains(response, "Approve one as Editor")
        self.assertNotContains(response, "delete_selected")

    def test_confirmation_page_requires_identity_check(self):
        response = self.act("approve_editor", [self.pending.pk], index="0")
        self.assertContains(response, "Check identity first")
        self.assertContains(response, self.pending.reference)
        self.assertContains(response, 'name="identity_checked"')
        self.act("approve_editor", [self.pending.pk], confirm="yes")
        user = User.objects.get(email="volunteer@example.test")
        self.assertFalse(user.is_active)
        self.assertTrue(PendingRequest.objects.exists())

    def test_approve_as_editor(self):
        self.approve()
        user = User.objects.get(email="volunteer@example.test")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["Editors"])
        self.assertFalse(user.user_permissions.exists())
        self.assertFalse(PendingRequest.objects.exists())
        client = Client()
        self.assertRedirects(self.sign_in("volunteer@example.test", self.password, client=client), "/admin/",
                             fetch_redirect_response=False)
        self.assertEqual(client.get("/admin/").status_code, 200)

    def test_approve_as_organizer(self):
        self.approve("approve_organizer")
        user = User.objects.get(email="volunteer@example.test")
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["Event organizers"])
        self.assertTrue(user.has_perm("events.view_attendees"))
        self.assertFalse(user.has_perm("wagtailadmin.access_admin"))
        self.assertRedirects(self.sign_in("volunteer@example.test", self.password), "/organizer/events/",
                             fetch_redirect_response=False)

    def test_one_at_a_time(self):
        self.request_access("second@example.test", secret())
        ids = list(PendingRequest.objects.values_list("pk", flat=True))
        self.act("approve_editor", ids, confirm="yes", identity_checked="yes")
        self.assertFalse(User.objects.filter(is_active=True).exclude(pk=self.admin.pk).exists())
        self.assertEqual(PendingRequest.objects.count(), 2)

    def test_missing_group_changes_nothing(self):
        Group.objects.filter(name="Editors").delete()
        self.approve()
        user = User.objects.get(email="volunteer@example.test")
        self.assertFalse(user.is_active or user.groups.exists())
        self.assertTrue(PendingRequest.objects.exists())

    def test_old_deactivated_account_cannot_be_approved(self):
        old = User.objects.create_user("former", "former@example.test", secret(), is_active=False)
        User.objects.filter(pk=old.pk).update(last_login=timezone.now() - timedelta(days=90))
        stale = PendingRequest.objects.create(user=old)
        self.act("approve_editor", [stale.pk], confirm="yes", identity_checked="yes")
        old.refresh_from_db()
        self.assertFalse(old.is_active or old.groups.exists())
        # An account created long before its request is refused too, even if it never signed in.
        dormant = User.objects.create_user("dormant", "dormant@example.test", secret(), is_active=False)
        User.objects.filter(pk=dormant.pk).update(date_joined=timezone.now() - timedelta(days=30))
        request = PendingRequest.objects.create(user=dormant)
        self.act("approve_organizer", [request.pk], confirm="yes", identity_checked="yes")
        dormant.refresh_from_db()
        self.assertFalse(dormant.is_active or dormant.groups.exists())

    def test_only_superusers_can_see_or_approve(self):
        staff = User.objects.create_user("helper", "helper@example.test", secret(), is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(content_type__app_label="staging"))
        self.client.force_login(staff)
        self.assertEqual(self.client.get(CHANGELIST).status_code, 403)
        self.approve()
        self.assertFalse(User.objects.get(email="volunteer@example.test").is_active)
        self.client.logout()
        self.assertEqual(self.client.get(CHANGELIST).status_code, 302)

    def test_reject_deletes_only_untouched_requests(self):
        self.assertContains(self.act("reject_requests", [self.pending.pk]), "Reject account requests")
        self.act("reject_requests", [self.pending.pk], confirm="yes")
        self.assertFalse(User.objects.filter(email="volunteer@example.test").exists())
        keeper = User.objects.create_user("keeper", "keeper@example.test", secret())
        request = PendingRequest.objects.create(user=keeper)
        self.act("reject_requests", [request.pk], confirm="yes")
        self.assertTrue(User.objects.filter(pk=keeper.pk, is_active=True).exists())
        self.assertFalse(PendingRequest.objects.exists())

    def test_sign_in_page_shows_pending_count_to_superusers(self):
        self.assertContains(self.client.get("/review/"), "1 waiting.")
