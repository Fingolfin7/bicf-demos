"""Signed, unforgeable links. Nothing secret is stored; signatures use SECRET_KEY
(rotate with SECRET_KEY_FALLBACKS to keep existing links working)."""

from django.core import signing

CANCEL = "cancel"
OFFER = "offer"
THANKS = "thanks"


def make(registration, purpose):
    return signing.dumps(str(registration.public_id), salt=f"events.{purpose}")


def read(token, purpose, max_age=None):
    """Return the registration public_id string, or None if invalid/expired."""
    try:
        value = signing.loads(token, salt=f"events.{purpose}", max_age=max_age)
    except (signing.BadSignature, ValueError, TypeError):
        return None
    return value if isinstance(value, str) else None
