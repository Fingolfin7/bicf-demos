"""Password-recovery mail.

With real email on, any volunteer account that ``recovery.eligible_user`` accepts can get a
link at its own saved address. Otherwise only the verified owner from ``events.inbox`` can.
Requests return immediately; a single in-process worker decides, after the
request has finished, whether anything is sent. Nothing is stored, nothing is
retried, and logs carry no addresses, tokens, keys or provider responses.
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import requests
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.db import connections
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from events import conf, inbox
from .recovery import eligible_user

logger = logging.getLogger(__name__)

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
TIMEOUT = (5, 10)  # connect, read (seconds)
MAX_PENDING = 3  # one running plus a short queue; extra requests are dropped
MAX_EXPIRY = 30 * 60
SUBJECT = "Reset your BICF password"

_slots = threading.BoundedSemaphore(MAX_PENDING)
_lock = threading.Lock()
_executor = None


def _get_executor():
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bicf-recovery")
        return _executor


def queue_reset(email):
    """Called by the rate-limited public view with a normalized address.

    Does no database or network work and behaves identically whether or not an
    account exists, so the response reveals nothing.
    """
    if not isinstance(email, str) or not email or len(email) > 254:
        return
    if not _slots.acquire(blocking=False):
        logger.info("Password recovery request dropped: worker busy")
        return
    try:
        _get_executor().submit(_work, email)
    except Exception:  # e.g. interpreter shutdown
        _slots.release()
        logger.warning("Password recovery request dropped: worker unavailable")


def _close_db():
    connections.close_all()


def _work(email):
    try:
        outcome = _send(email)
        logger.info("Password recovery request handled: %s", outcome)
    except Exception as exc:  # never let details of the failure escape
        logger.warning("Password recovery mail failed: %s", type(exc).__name__)
    finally:
        try:
            _close_db()
        finally:
            _slots.release()


def _expiry_seconds():
    timeout = getattr(settings, "PASSWORD_RESET_TIMEOUT", None)
    if isinstance(timeout, int) and not isinstance(timeout, bool) and 0 < timeout <= MAX_EXPIRY:
        return timeout
    return None


def _send(email):
    owner = inbox.recipient()  # staging, pinned host/site, Brevo key, sender == verified owner
    site = "https://" + settings.HOST
    if not (owner or conf.live_email()) or settings.SITE_URL != site:
        return "not configured"
    expiry = _expiry_seconds()
    if expiry is None:
        return "not configured"
    is_owner = bool(owner) and email.casefold() == owner.casefold()
    if not is_owner and not conf.delivers_to(email):
        return "not eligible"
    user = eligible_user(email)
    # Re-check against fresh data; the request address is never used as a destination.
    if user is None or (user.email or "").casefold() != email.casefold() or is_owner and not inbox.allowed(user):
        return "not eligible"
    target = owner if is_owner else user.email

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    link = settings.SITE_URL + reverse("recovery_confirm", kwargs={"uidb64": uid, "token": token})
    if not link.startswith(site + "/"):
        return "not configured"
    return _post(target, _body(link, expiry // 60))


def _body(link, minutes):
    return (
        "Hello,\n"
        "\n"
        "Someone asked to reset the password for your BICF volunteer account.\n"
        "\n"
        f"To choose a new password, open this link within {minutes} minutes:\n"
        "\n"
        f"{link}\n"
        "\n"
        "The link stops working once your password has been changed or when it expires.\n"
        "\n"
        "If you did not ask for this, you can ignore this email. Your password will not change.\n"
        "\n"
        "BICF\n"
    )


def _post(target, text):
    data = {
        "sender": {"email": settings.BREVO_SENDER_EMAIL, "name": getattr(settings, "BREVO_SENDER_NAME", "BICF")},
        "to": [{"email": target}],
        "subject": SUBJECT,
        "textContent": text,
    }
    try:
        response = requests.post(
            BREVO_URL,
            json=data,
            headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"},
            timeout=TIMEOUT,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        return f"network error ({type(exc).__name__})"
    status = response.status_code
    response.close()  # the body is never read
    if 200 <= status < 300:
        return f"accepted (HTTP {status})"
    return f"rejected (HTTP {status})"
