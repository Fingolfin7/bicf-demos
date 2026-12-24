"""Short privacy notice for signup sheets, its version and the signed form token.

The notice is built from the sheet, its active questions and the retention period.
Its version is a hash of everything that shapes what a visitor agrees to, so the
server can tell when a form was loaded before the sheet or notice changed. The
signed token carries only the sheet id and that version, never personal data.

This is draft wording. It makes no legal claims and leadership still has to approve it.
"""

import hashlib
import json
from dataclasses import dataclass

from django.core import signing

from . import conf

PRIVACY_URL = "/privacy/"
NOTICE_SCHEMA = "draft1"  # bump when the wording below changes
TOKEN_SALT = "events.notice"
TOKEN_MAX_AGE = 2 * 24 * 3600
TOKEN_FIELD = "notice_token"

STALE_MESSAGE = ("This form or its privacy notice changed after you opened it. "
                 "Please read the updated notice, tick the box again and send.")

CONSENT_WORDING = "I have read the privacy notice above and agree that BICF may use my details for this sign-up."


@dataclass(frozen=True)
class Notice:
    paragraphs: tuple
    consent_wording: str
    version: str

    @property
    def text(self):
        """Exact plain text stored with each registration."""
        return "\n".join(self.paragraphs)


def retention_days(event):
    from staging.retention import registration_days

    return registration_days(event)


def active_questions(event):
    return list(event.questions.filter(is_active=True).order_by("position", "id"))


def _audience(event):
    if event.sensitive or (event.pk and event.organizers.exists()):
        return "the organizers assigned to this sheet and the site administrators"
    return "authorized event organizers and the site administrators"


def _paragraphs(event, days):
    purpose = (event.privacy_purpose or "").strip().rstrip(".")
    if not purpose:
        purpose = "to run this form" if event.standalone else "to organize this event and contact you about it"
    after = "responses close" if event.standalone else "the event ends"
    plural = "" if days == 1 else "s"
    live = conf.live_email()
    if live and event.standalone:
        mail = "We email you a confirmation and anything else about this form. Brevo delivers these emails for us."
    elif live:
        mail = ("We email you about this booking: a confirmation, any changes and a reminder. "
                "Brevo delivers these emails for us.")
    else:
        mail = "Email is switched off on this copy of the site."
    return (
        "Draft notice. This website is still being tested, and church leadership has not approved the wording yet.",
        f"We use your answers {purpose}.",
        "We ask for your name and email. Phone, notes and any question marked optional can be left blank. "
        "Please do not share health details, faith matters or prayer requests here.",
        f"Access is limited to {_audience(event)}. The services that host this website store it for us.",
        f"Automatic deletion is scheduled for {days} day{plural} after {after}.",
        mail,
        "Canceling your place uses the link on your receipt and does not delete your details. "
        "To ask for a copy or for deletion, see the privacy page.",
    )


def _question_fingerprint(questions):
    return [[str(q.key), q.label, q.kind, bool(q.required), q.choices or "", q.help_text or ""]
            for q in questions]


def review_key(notice, questions):
    """Device convenience only. The signed, sheet-specific submission check stays separate."""
    data = [NOTICE_SCHEMA, notice.text, notice.consent_wording,
            [q[1:] for q in _question_fingerprint(questions)]]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def current_notice(event, questions=None):
    """The notice a visitor sees now for this sheet and these active questions."""
    if questions is None:
        questions = active_questions(event)
    paragraphs = _paragraphs(event, retention_days(event))
    payload = json.dumps({
        "schema": NOTICE_SCHEMA,
        "sheet": [event.pk, event.slug, bool(event.sensitive)],
        "notice": list(paragraphs),
        "consent": CONSENT_WORDING,
        "questions": _question_fingerprint(questions),
    }, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return Notice(paragraphs=paragraphs, consent_wording=CONSENT_WORDING, version=f"{NOTICE_SCHEMA}-{digest}")


def make_token(event, notice):
    return signing.dumps({"e": event.pk, "v": notice.version}, salt=TOKEN_SALT)


def token_matches(token, event, notice):
    """True only for a recent, untampered token issued for this sheet and this exact notice."""
    try:
        data = signing.loads(token or "", salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except (signing.BadSignature, ValueError, TypeError):
        return False
    return isinstance(data, dict) and data.get("e") == event.pk and data.get("v") == notice.version


# ---------------------------------------------------------------- organizer access


def can_view_attendees(user, event):
    """Sensitive sheets: only superusers, or assigned organizers who also hold the
    attendee permission. Never every organizer, even when nobody is assigned."""
    if not (user.is_authenticated and user.is_active):
        return False
    if user.is_superuser:
        return True
    if not user.has_perm("events.view_attendees"):
        return False
    assigned = event.organizers.filter(pk=user.pk).exists()
    if event.sensitive:
        return assigned
    return assigned or not event.organizers.exists()
