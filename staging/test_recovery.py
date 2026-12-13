import secrets
import string
import sys
import types
from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import CommonPasswordValidator
from django.contrib.auth.tokens import PasswordResetTokenGenerator, default_token_generator
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from bicf import gate
from events import inbox

from . import recovery
from .models import PendingRequest

User = get_user_model()


def secret():
    """Fresh throwaway password for each use."""
    return "t-" + secrets.token_urlsafe(18)


def numeric_password():
    return "".join(secrets.choice(string.digits) for _ in range(12))


def short_password():
    return secrets.token_urlsafe(6)[:5]


def common_password():
    return secrets.choice([p for p in CommonPasswordValidator().passwords if len(p) >= 8])


def link(user, age=None):
    """Reset path for user, optionally with a token minted `age` ago."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    if age is None:
        token = default_token_generator.make_token(user)
    else:
        with patch.object(PasswordResetTokenGenerator, "_now", return_value=datetime.now() - age):
            token = default_token_generator.make_token(user)
    return reverse("recovery_confirm", kwargs={"uidb64": uid, "token": token})


@override_settings(STAGING=True, PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class RecoveryTestCase(TestCase):
    def setUp(self):
        cache.clear()
        for target in ("socket.socket.connect", "socket.create_connection"):
            guard = patch(target, side_effect=AssertionError("tests must not open network connections"))
            guard.start()
            self.addCleanup(guard.stop)

    def tearDown(self):
        self.assertEqual(mail.outbox, [])

    def roles(self):
        call_command("setup_church_roles", stdout=StringIO())
        call_command("setup_event_groups", stdout=StringIO())

    def volunteer(self, email="volunteer@example.test", group=None, **extra):
        password = secret()
        user = User.objects.create_user(email, email, password, **extra)
        if group:
            user.groups.add(Group.objects.get(name=group))
        return user, password

    def sign_in(self, identifier, password, client=None):
        return (client or self.client).post("/review/", {"username": identifier, "password": password})

    def ask(self, email, client=None):
        return (client or self.client).post("/password-reset/", {"email": email})

    def open_form(self, user, client, url=None):
        """Follow the emailed link; return the URL of the form page (token kept in the session)."""
        response = client.get(url or link(user))
        self.assertEqual(response.status_code, 302)
        return response["Location"]

    def reset(self, user, password, client=None, confirm=None, url=None):
        client = client or Client()
        form_url = self.open_form(user, client, url)
        return client.post(form_url, {"new_password1": password, "new_password2": confirm or password})

    def assertPrivatePage(self, response):
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertNotContains(response, "<script", status_code=response.status_code)

    def assertInvalidLink(self, response):
        self.assertContains(response, "This link no longer works")
        self.assertNotContains(response, 'name="new_password1"')


class EligibilityTests(RecoveryTestCase):
    def test_single_active_volunteer_in_any_role(self):
        self.roles()
        for index, group in enumerate(("Editors", "Event organizers", None)):
            user, _ = self.volunteer(f"v{index}@example.test", group)
            self.assertEqual(recovery.eligible_user(f"  V{index}@Example.TEST "), user)

    def test_unknown_or_malformed_addresses(self):
        self.volunteer()
        for value in ("nobody@example.test", "", None, "volunteer", "x" * 250 + "@example.test"):
            self.assertIsNone(recovery.eligible_user(value), value)

    def test_inactive_pending_and_unusable_accounts(self):
        self.volunteer("idle@example.test", is_active=False)
        waiting, _ = self.volunteer("waiting@example.test", is_active=False)
        PendingRequest.objects.create(user=waiting)
        stale, _ = self.volunteer("stale@example.test")
        PendingRequest.objects.create(user=stale)
        locked, _ = self.volunteer("locked@example.test")
        locked.set_unusable_password()
        locked.save()
        for email in ("idle@example.test", "waiting@example.test", "stale@example.test", "locked@example.test"):
            self.assertIsNone(recovery.eligible_user(email), email)

    def test_staff_and_superusers_are_never_eligible(self):
        self.volunteer("helper@example.test", is_staff=True)
        User.objects.create_superuser("chief", "chief@example.test", secret())
        self.assertIsNone(recovery.eligible_user("helper@example.test"))
        self.assertIsNone(recovery.eligible_user("chief@example.test"))

    def test_only_the_verified_staging_owner_among_privileged_accounts(self):
        owner = "owner@example.org"
        User.objects.create_superuser("owner", owner, secret())
        User.objects.create_superuser("deputy", "deputy@example.org", secret())
        self.volunteer("helper@example.org", is_staff=True)
        with override_settings(HOST=inbox.TEST_HOST, SITE_URL="https://" + inbox.TEST_HOST,
                               BREVO_API_KEY=secrets.token_hex(16), BICF_TEST_RECIPIENT=owner,
                               BREVO_SENDER_EMAIL=owner):
            self.assertEqual(recovery.eligible_user(owner).username, "owner")
            self.assertIsNone(recovery.eligible_user("deputy@example.org"))
            self.assertIsNone(recovery.eligible_user("helper@example.org"))
        self.assertIsNone(recovery.eligible_user(owner))  # not configured: no privileged resets

    def test_duplicates_and_username_collisions_are_ignored(self):
        User.objects.create_user("first", "shared@example.test", secret())
        User.objects.create_user("second", "SHARED@example.test", secret())
        User.objects.create_user("clash@example.test", "", secret())
        User.objects.create_user("someone", "clash@example.test", secret())
        User.objects.create_user("named@example.test", "other@example.test", secret())
        for email in ("shared@example.test", "clash@example.test", "named@example.test"):
            self.assertIsNone(recovery.eligible_user(email), email)
        self.assertEqual(recovery.eligible_user("other@example.test").username, "named@example.test")


@patch.object(recovery, "queue_reset")
class RequestTests(RecoveryTestCase):
    def test_sign_in_page_links_to_recovery(self, queue):
        self.assertContains(self.client.get("/review/"), 'href="/password-reset/">Forgot password?</a>')

    def test_request_page_is_public_private_and_script_free(self, queue):
        for url in ("/password-reset/", "/password-reset/sent/", "/password-reset/done/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertContains(response, 'href="/review/"')
            self.assertPrivatePage(response)
        self.assertContains(self.client.get("/password-reset/"), 'name="csrfmiddlewaretoken"')
        for url in ("/password-reset/sent/", "/password-reset/done/"):
            self.assertEqual(self.client.post(url).status_code, 405)

    def test_every_valid_request_gets_the_same_response_and_only_the_email_is_queued(self, queue):
        self.roles()
        self.volunteer("live@example.test", "Editors")
        self.volunteer("idle@example.test", is_active=False)
        self.volunteer("helper@example.test", is_staff=True)
        User.objects.create_user("a", "dup@example.test", secret())
        User.objects.create_user("b", "dup@example.test", secret())
        responses = []
        for email in ("  Live@Example.TEST ", "nobody@example.test", "idle@example.test",
                      "helper@example.test", "dup@example.test"):
            queue.reset_mock()
            with self.assertNumQueries(0):  # no account lookup in the request itself
                response = self.ask(email)
            queue.assert_called_once_with(email.strip().lower())
            responses.append((response.status_code, response["Location"]))
        self.assertEqual(set(responses), {(302, "/password-reset/sent/")})
        page = self.client.get("/password-reset/sent/")
        self.assertContains(page, "If this address is eligible")

    def test_invalid_address_is_not_queued(self, queue):
        for value in ("not-an-address", "", "a@b@example.test", "x" * 250 + "@example.test"):
            response = self.ask(value)
            self.assertEqual(response.status_code, 200, value)
            self.assertContains(response, 'class="errors"')
        queue.assert_not_called()

    def test_csrf_is_required(self, queue):
        response = self.ask("live@example.test", client=Client(enforce_csrf_checks=True))
        self.assertEqual(response.status_code, 403)
        queue.assert_not_called()

    def test_per_address_limit_is_silent(self, queue):
        responses = {self.ask(email)["Location"] for email in ["a@example.test", "A@example.test"] * 3}
        self.assertEqual(responses, {"/password-reset/sent/"})
        self.assertEqual(queue.call_count, recovery.EMAIL_LIMIT)
        self.ask("b@example.test")
        queue.assert_called_with("b@example.test")

    def test_overall_queue_limit_is_silent(self, queue):
        with patch.object(recovery, "QUEUE_LIMIT", 2):
            statuses = [self.ask(f"n{i}@example.test").status_code for i in range(4)]
        self.assertEqual(statuses, [302] * 4)
        self.assertEqual(queue.call_count, 2)

    def test_overall_post_limit(self, queue):
        with patch.object(gate, "RESET_POSTS", 3):
            statuses = [self.ask(f"m{i}@example.test").status_code for i in range(5)]
        self.assertEqual(statuses, [302, 302, 302, 429, 429])
        self.assertEqual(queue.call_count, 3)


class QueueWrapperTests(RecoveryTestCase):
    def fake_mail(self, **behaviour):
        module = types.ModuleType("staging.recovery_mail")
        module.queue_reset = Mock(**behaviour)
        return module

    def test_wrapper_passes_only_the_normalized_email(self):
        module = self.fake_mail()
        with patch.dict(sys.modules, {"staging.recovery_mail": module}):
            response = self.ask(" Some.One@Example.TEST ")
        module.queue_reset.assert_called_once_with("some.one@example.test")
        self.assertEqual(response["Location"], "/password-reset/sent/")

    def test_mail_failures_do_not_change_the_response(self):
        module = self.fake_mail(side_effect=RuntimeError("boom"))
        with patch.dict(sys.modules, {"staging.recovery_mail": module}):
            response = self.ask("someone@example.test")
        self.assertEqual((response.status_code, response["Location"]), (302, "/password-reset/sent/"))


class ConfirmTests(RecoveryTestCase):
    def setUp(self):
        super().setUp()
        self.roles()
        self.user, self.old = self.volunteer("volunteer@example.test", "Editors")

    def test_url_api(self):
        self.assertEqual(reverse("recovery_confirm", kwargs={"uidb64": "MQ", "token": "abc-123"}),
                         "/password-reset/MQ/abc-123/")

    def test_full_reset_signs_out_old_sessions_and_keeps_roles(self):
        old_session = Client()
        self.sign_in("volunteer@example.test", self.old, client=old_session)
        self.assertEqual(old_session.get("/admin/").status_code, 200)
        self.user.refresh_from_db()  # Tokens include the last login timestamp.
        before = (self.user.is_active, self.user.is_staff, self.user.is_superuser,
                  list(self.user.groups.all()), list(self.user.user_permissions.all()))

        client = Client()
        url = link(self.user)
        first = client.get(url)
        self.assertEqual(first.status_code, 302)
        self.assertTrue(first["Location"].endswith("/set-password/"))
        self.assertNotIn(url.rstrip("/").rsplit("/", 1)[1], first["Location"])  # token leaves the URL
        form_page = client.get(first["Location"])
        self.assertContains(form_page, 'name="new_password1"')
        self.assertContains(form_page, 'autocomplete="new-password"')
        self.assertPrivatePage(form_page)

        new = secret()
        response = client.post(first["Location"], {"new_password1": new, "new_password2": new})
        self.assertRedirects(response, "/password-reset/done/", fetch_redirect_response=False)
        self.assertContains(client.get("/password-reset/done/"), "Password changed")
        self.assertNotIn("_auth_user_id", client.session)  # no automatic sign-in

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new))
        self.assertEqual(before, (self.user.is_active, self.user.is_staff, self.user.is_superuser,
                                  list(self.user.groups.all()), list(self.user.user_permissions.all())))
        self.assertRedirects(old_session.get("/admin/"), "/review/?next=/admin/", fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", old_session.session)

        self.assertEqual(self.sign_in("volunteer@example.test", self.old, client=Client()).status_code, 200)
        fresh = Client()
        self.assertRedirects(self.sign_in("volunteer@example.test", new, client=fresh), "/admin/",
                             fetch_redirect_response=False)
        self.assertEqual(fresh.get("/admin/").status_code, 200)

    def test_links_work_once(self):
        url = link(self.user)
        client = Client()
        form_url = self.open_form(self.user, client, url)
        new = secret()
        client.post(form_url, {"new_password1": new, "new_password2": new})
        self.assertInvalidLink(client.get(form_url))
        self.assertInvalidLink(Client().get(url))
        self.assertInvalidLink(Client().get(url, follow=True))
        response = Client().post(form_url, {"new_password1": secret(), "new_password2": secret()})
        self.assertInvalidLink(response)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new))

    def test_links_expire_after_thirty_minutes(self):
        self.assertInvalidLink(Client().get(link(self.user, age=timedelta(minutes=31))))
        self.assertEqual(Client().get(link(self.user, age=timedelta(minutes=29))).status_code, 302)

    def test_tampered_links(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        other, _ = self.volunteer("other@example.test")
        other_uid = urlsafe_base64_encode(force_bytes(other.pk))
        for url in (f"/password-reset/{uid}/{token[:-1]}x/", f"/password-reset/{other_uid}/{token}/",
                    f"/password-reset/{uid}/set-password/", f"/password-reset/zz/{token}/"):
            response = Client().get(url)
            self.assertInvalidLink(response)
            self.assertPrivatePage(response)

    def test_ineligible_accounts_get_no_working_link(self):
        staff, _ = self.volunteer("helper@example.test", is_staff=True)
        chief = User.objects.create_superuser("chief", "chief@example.test", secret())
        waiting, _ = self.volunteer("waiting@example.test", is_active=False)
        PendingRequest.objects.create(user=waiting)
        for user in (staff, chief, waiting):
            self.assertInvalidLink(Client().get(link(user)))

    def test_eligibility_is_rechecked_when_link_is_opened(self):
        url = link(self.user)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertInvalidLink(Client().get(url))

    def test_changes_after_opening_the_form_block_the_reset(self):
        changes = [{"is_active": False}, {"is_staff": True}, {"is_superuser": True}]
        for change in changes:
            User.objects.filter(pk=self.user.pk).update(is_active=True, is_staff=False, is_superuser=False)
            client = Client()
            form_url = self.open_form(self.user, client)
            User.objects.filter(pk=self.user.pk).update(**change)
            new = secret()
            self.assertInvalidLink(client.post(form_url, {"new_password1": new, "new_password2": new}))
            self.user.refresh_from_db()
            self.assertTrue(self.user.check_password(self.old), change)
        # A second account taking the same address makes it ambiguous, so the reset stops too.
        User.objects.filter(pk=self.user.pk).update(is_active=True, is_staff=False, is_superuser=False)
        client = Client()
        form_url = self.open_form(self.user, client)
        User.objects.create_user("copycat", "VOLUNTEER@example.test", secret())
        new = secret()
        self.assertInvalidLink(client.post(form_url, {"new_password1": new, "new_password2": new}))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old))

    def test_validation(self):
        client = Client()
        form_url = self.open_form(self.user, client)
        cases = [(secret(), secret()), (numeric_password(), None), (short_password(), None),
                 ("volunteer@example.test", None), (common_password(), None)]
        for password, confirm in cases:
            response = client.post(form_url, {"new_password1": password, "new_password2": confirm or password})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
            self.assertContains(response, 'class="errors"')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old))
        new = secret()
        response = client.post(form_url, {"new_password1": new, "new_password2": new})
        self.assertRedirects(response, "/password-reset/done/", fetch_redirect_response=False)

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        form_url = self.open_form(self.user, client)
        new = secret()
        self.assertEqual(client.post(form_url, {"new_password1": new, "new_password2": new}).status_code, 403)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old))

    def test_no_sign_in_or_admin_access_after_reset(self):
        client = Client()
        response = self.reset(self.user, secret(), client=client)
        self.assertRedirects(response, "/password-reset/done/", fetch_redirect_response=False)
        for url in ("/admin/", "/staff/", "/staff/auth/user/", "/organizer/events/"):
            self.assertRedirects(client.get(url), f"/review/?next={url}", fetch_redirect_response=False,
                                 msg_prefix=url)


class NoOtherResetRoutesTests(RecoveryTestCase):
    def test_django_reset_routes_are_not_installed(self):
        for name in ("admin_password_reset", "password_reset", "password_reset_confirm"):
            with self.assertRaises(NoReverseMatch, msg=name):
                reverse(name)

    def other_reset_urls(self, user):
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        urls = ["/admin/password_reset/", f"/admin/password_reset/confirm/{uid}/{token}/",
                "/staff/password_reset/", "/accounts/password_reset/", f"/reset/{uid}/{token}/"]
        # Wagtail may keep its routes registered and refuse in the view; try them wherever they are.
        for name, kwargs in (("wagtailadmin_password_reset", {}),
                             ("wagtailadmin_password_reset_confirm", {"uidb64": uid, "token": token})):
            try:
                urls.append(reverse(name, kwargs=kwargs))
            except NoReverseMatch:
                pass
        return urls

    def assertBlocked(self):
        user, old = self.volunteer()
        for url in self.other_reset_urls(user):
            client = Client()
            response = client.get(url)
            self.assertNotEqual(response.status_code, 200, url)
            if response.status_code == 302:
                self.assertNotIn("set-password", response["Location"], url)
            new = secret()
            response = client.post(url, {"email": user.email, "new_password1": new, "new_password2": new})
            self.assertNotEqual(response.status_code, 200, url)
        user.refresh_from_db()
        self.assertTrue(user.check_password(old))

    def test_other_reset_paths_are_blocked_on_staging(self):
        self.assertBlocked()

    @override_settings(STAGING=False)
    def test_other_reset_paths_are_blocked_outside_staging(self):
        self.assertBlocked()
