import re
import secrets
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import requests
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import resolve
from django.utils.http import urlsafe_base64_decode

from events import inbox
from staging import recovery_mail

SITE = "https://" + inbox.TEST_HOST
OWNER = f"owner-{secrets.token_hex(6)}@example.org"
API_KEY = "key-" + secrets.token_urlsafe(24)
REAL_GET_EXECUTOR = recovery_mail._get_executor


class Response:
    def __init__(self, status):
        self.status_code = status
        self.closed = False

    def close(self):
        self.closed = True

    @property
    def text(self):
        raise AssertionError("response body must not be read")

    content = text

    def json(self):
        raise AssertionError("response body must not be read")


class ManualExecutor:
    """Records submitted jobs so each test decides when the worker runs."""

    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append((fn, args))

    def run_all(self):
        while self.jobs:
            fn, args = self.jobs.pop(0)
            fn(*args)


@override_settings(STAGING=True, HOST=inbox.TEST_HOST, SITE_URL=SITE, BICF_TEST_RECIPIENT=OWNER,
                   BREVO_SENDER_EMAIL=OWNER, BREVO_API_KEY=API_KEY)
class RecoveryMailTest(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("owner", email=OWNER, password=secrets.token_urlsafe(16))
        self.eligible = Mock(return_value=self.owner)
        for p in (patch("staging.recovery_mail.eligible_user", self.eligible),
                  patch("staging.recovery_mail._close_db")):
            p.start()
            self.addCleanup(p.stop)
        self.close_db = recovery_mail._close_db
        p = patch("staging.recovery_mail.requests.post", return_value=Response(201))
        self.post = p.start()
        self.addCleanup(p.stop)
        self.executor = ManualExecutor()
        p = patch("staging.recovery_mail._get_executor", return_value=self.executor)
        p.start()
        self.addCleanup(p.stop)
        # Runs first on cleanup, so no test can leave a worker slot taken.
        self.addCleanup(self.executor.run_all)

    def request(self, email=OWNER):
        with self.assertNumQueries(0):
            self.assertIsNone(recovery_mail.queue_reset(email))
        with self.assertLogs("staging.recovery_mail", "INFO") as logs:
            self.executor.run_all()
        return "\n".join(logs.output)

    def sent(self):
        self.assertEqual(self.post.call_count, 1)  # never retried
        return self.post.call_args

    def test_sends_only_to_pinned_owner_with_valid_link(self):
        log = self.request()
        call = self.sent()
        self.assertEqual(call.args, (recovery_mail.BREVO_URL,))
        self.assertTrue(recovery_mail.BREVO_URL.startswith("https://"))
        self.assertIs(call.kwargs["allow_redirects"], False)
        self.assertTrue(call.kwargs["timeout"])
        self.assertEqual(call.kwargs["headers"]["api-key"], API_KEY)
        data = call.kwargs["json"]
        self.assertEqual(data["to"], [{"email": OWNER}])
        self.assertEqual(set(data), {"sender", "to", "subject", "textContent"})  # no cc/bcc/html/tags/headers
        text = data["textContent"]
        links = re.findall(r"https?://\S+", text)
        self.assertEqual(len(links), 1)
        url = urlsplit(links[0])
        self.assertEqual((url.scheme, url.netloc, url.query, url.fragment), ("https", inbox.TEST_HOST, "", ""))
        match = resolve(url.path)
        self.assertEqual(match.url_name, "recovery_confirm")
        self.assertEqual(urlsafe_base64_decode(match.kwargs["uidb64"]).decode(), str(self.owner.pk))
        self.assertTrue(default_token_generator.check_token(self.owner, match.kwargs["token"]))
        self.assertNotIn(match.kwargs["token"], data["subject"])
        self.assertIn("30 minutes", text)
        self.assertIn("ignore", text)
        self.assertNotIn("<", text)
        self.eligible.assert_called_once_with(OWNER)
        self.close_db.assert_called_once()
        for secret in (OWNER, API_KEY, match.kwargs["token"], match.kwargs["uidb64"]):
            self.assertNotIn(secret, log)
        self.assertIn("HTTP 201", log)

    def test_request_returns_before_any_eligibility_check(self):
        recovery_mail.queue_reset(OWNER)
        self.eligible.assert_not_called()
        self.post.assert_not_called()
        self.assertEqual(len(self.executor.jobs), 1)

    def test_unknown_and_other_addresses_get_the_same_prompt_response_and_no_mail(self):
        other = User.objects.create_superuser("other", email=f"other-{secrets.token_hex(4)}@example.org")
        for email in (f"nobody-{secrets.token_hex(4)}@example.org", other.email):
            self.eligible.return_value = other
            log = self.request(email)
            self.assertNotIn(email, log)
        self.post.assert_not_called()
        self.eligible.assert_not_called()  # only the pinned owner's address is ever looked up

    def test_denied_users_get_no_mail(self):
        staff = User.objects.create_user("staff", email=OWNER.upper(), is_staff=True)
        other = User.objects.create_superuser("other2", email=f"x-{secrets.token_hex(4)}@example.org")
        inactive = User(pk=self.owner.pk, username="owner", email=OWNER, is_superuser=True, is_active=False)
        for user in (None, staff, other, inactive):
            self.eligible.return_value = user
            self.request()
        self.post.assert_not_called()

    def test_disabled_or_mismatched_configuration_sends_nothing(self):
        cases = [
            {"STAGING": False},
            {"HOST": "example.org"},
            {"EVENTS_LIVE_EMAIL": True, "SITE_URL": "https://example.org"},
            {"SITE_URL": "https://example.org"},
            {"SITE_URL": "http://" + inbox.TEST_HOST},
            {"BREVO_API_KEY": ""},
            {"BICF_TEST_RECIPIENT": ""},
            {"BREVO_SENDER_EMAIL": f"s-{secrets.token_hex(4)}@example.org"},
            {"PASSWORD_RESET_TIMEOUT": 3 * 24 * 3600},
            {"PASSWORD_RESET_TIMEOUT": 0},
        ]
        for overrides in cases:
            with self.subTest(overrides), self.settings(**overrides):
                self.request()
        self.post.assert_not_called()
        self.eligible.assert_not_called()

    def test_owner_demoted_after_request_gets_nothing(self):
        recovery_mail.queue_reset(OWNER)
        User.objects.filter(pk=self.owner.pk).update(is_superuser=False)
        self.owner.refresh_from_db()
        with self.assertLogs("staging.recovery_mail", "INFO"):
            self.executor.run_all()
        self.post.assert_not_called()

    def test_volunteers_get_a_link_when_real_email_is_on(self):
        volunteer = User.objects.create_user("vera", email="vera@church-member.cz", password=secrets.token_urlsafe(16))
        self.eligible.return_value = volunteer
        with self.settings(EVENTS_LIVE_EMAIL=False):
            self.request(volunteer.email)
        self.post.assert_not_called()
        with self.settings(EVENTS_LIVE_EMAIL=True):
            log = self.request("vera@church-member.cz")
            self.assertEqual(self.sent().kwargs["json"]["to"], [{"email": volunteer.email}])
            self.assertNotIn("vera", log)
            self.post.reset_mock()
            self.eligible.return_value = None  # inactive, waiting for approval, another administrator…
            self.request("vera@church-member.cz")
            self.eligible.return_value = self.owner  # never the account of a different address
            self.request("vera@church-member.cz")
        self.post.assert_not_called()

    def test_provider_error_is_status_only_and_not_retried(self):
        for status in (400, 429, 500):
            self.post.reset_mock()
            response = Response(status)
            self.post.return_value = response
            log = self.request()
            self.assertEqual(self.post.call_count, 1)
            self.assertTrue(response.closed)
            self.assertIn(f"HTTP {status}", log)
            self.assertNotIn(API_KEY, log)
            self.assertNotIn(OWNER, log)

    def test_network_and_unexpected_errors_are_swallowed_without_details(self):
        secret = secrets.token_urlsafe(16)
        self.post.side_effect = requests.ConnectionError(f"{secret} {OWNER} {API_KEY}")
        log = self.request()
        self.assertIn("ConnectionError", log)
        self.post.side_effect = None
        self.eligible.side_effect = ValueError(f"{secret} {OWNER}")
        log += self.request()
        self.assertIn("ValueError", log)
        for value in (secret, OWNER, API_KEY):
            self.assertNotIn(value, log)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.close_db.call_count, 2)

    def test_queue_is_bounded_and_slots_are_released(self):
        for _ in range(recovery_mail.MAX_PENDING + 3):
            recovery_mail.queue_reset(OWNER)
        self.assertEqual(len(self.executor.jobs), recovery_mail.MAX_PENDING)
        with self.assertLogs("staging.recovery_mail", "INFO"):
            self.executor.run_all()
        self.assertEqual(self.post.call_count, recovery_mail.MAX_PENDING)
        recovery_mail.queue_reset(OWNER)
        self.assertEqual(len(self.executor.jobs), 1)

    def test_failed_submit_releases_slot(self):
        broken = Mock()
        broken.submit.side_effect = RuntimeError("shutdown")
        with patch("staging.recovery_mail._get_executor", return_value=broken):
            for _ in range(recovery_mail.MAX_PENDING + 1):
                recovery_mail.queue_reset(OWNER)
        recovery_mail.queue_reset(OWNER)
        self.assertEqual(len(self.executor.jobs), 1)

    def test_invalid_input_is_ignored(self):
        for value in (None, "", 5, "a" * 250 + "@example.org"):
            recovery_mail.queue_reset(value)
        self.assertEqual(self.executor.jobs, [])

    def test_real_executor_is_single_worker(self):
        executor = REAL_GET_EXECUTOR()  # nothing is submitted, so no thread starts
        self.assertIs(executor, REAL_GET_EXECUTOR())
        self.assertEqual(executor._max_workers, 1)


@override_settings(STAGING=True, HOST=inbox.TEST_HOST, SITE_URL=SITE, BICF_TEST_RECIPIENT=OWNER,
                   BREVO_SENDER_EMAIL=OWNER, BREVO_API_KEY=API_KEY)
class OwnerRecoveryJourney(TestCase):
    def test_real_request_to_mail_to_reset(self):
        cache.clear()
        self.addCleanup(cache.clear)
        owner = User.objects.create_superuser("owner", email=OWNER, password=secrets.token_urlsafe(22))
        another = User.objects.create_user("volunteer", email="volunteer@example.org",
                                           password=secrets.token_urlsafe(22))
        jobs = ManualExecutor()
        with patch("staging.recovery_mail._get_executor", return_value=jobs), \
                patch("staging.recovery_mail._close_db"), \
                patch("staging.recovery_mail.requests.post", return_value=Response(201)) as post:
            for address in (another.email, OWNER.upper()):
                response = self.client.post("/password-reset/", {"email": address})
                self.assertRedirects(response, "/password-reset/sent/")
                jobs.run_all()
            self.assertEqual(post.call_count, 1)
            data = post.call_args.kwargs["json"]
            self.assertEqual(data["to"], [{"email": OWNER}])
            path = urlsplit(re.search(r"https://\S+", data["textContent"])[0]).path
        landing = self.client.get(path)
        self.assertEqual(landing.status_code, 302)
        self.assertContains(self.client.get(landing.url), "Choose a new password")
        new = secrets.token_urlsafe(25)
        self.assertRedirects(self.client.post(landing.url, {"new_password1": new, "new_password2": new}),
                             "/password-reset/done/")
        self.assertContains(self.client.get(path), "This link no longer works")
        owner.refresh_from_db()
        self.assertTrue(owner.check_password(new))
        self.assertTrue(owner.is_superuser)
        self.assertEqual(self.client.post("/review/", {"username": OWNER, "password": new}).status_code, 302)
