"""Owner-only, synthetic mail tests. No recipient is ever taken from a signup."""

import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from . import services
from .models import Registration, Slot

TEST_HOST = "bicf-staging.onrender.com"


def recipient():
    """Pin delivery to the independently configured, verified owner mailbox."""
    address = settings.BICF_TEST_RECIPIENT
    if not (settings.STAGING and settings.HOST == TEST_HOST and settings.SITE_URL == "https://" + TEST_HOST
            and settings.BREVO_API_KEY and address and address == settings.BREVO_SENDER_EMAIL):
        return None
    try:
        validate_email(address)
    except ValidationError:
        return None
    if any(c in address for c in ",;<>\r\n") or address.lower().endswith((".test", ".invalid")):
        return None
    if not get_user_model().objects.filter(is_active=True, is_superuser=True, email__iexact=address).exists():
        return None
    return address


def allowed(user):
    return bool(user.is_authenticated and user.is_superuser and user.is_active and user.email
                and user.email.casefold() == (recipient() or "").casefold())


def choices():
    return Slot.objects.select_related("event").filter(
        is_active=True, event__is_sample=True, event__is_published=True,
        event__is_template=False, event__status="scheduled", event__starts_at__gt=timezone.now(),
    ).order_by("event__starts_at", "position", "pk")


@transaction.atomic
def book(user, slot_id):
    if not allowed(user):
        raise PermissionDenied
    # Serialize the owner's clicks, including requests from two tabs.
    get_user_model().objects.select_for_update().get(pk=user.pk, is_active=True, is_superuser=True)
    if Registration.objects.filter(inbox_test=True, created_at__gt=timezone.now()-timedelta(minutes=1)).exists():
        raise services.RegistrationError("Please wait a minute before sending another test.")
    slot = choices().select_for_update(of=("self",)).filter(pk=slot_id).first()
    if not slot or slot.event.questions.filter(is_active=True, required=True).exists():
        raise services.RegistrationError("Choose an open sample with no required custom questions.")
    if Registration.objects.filter(slot=slot, inbox_test=True, status__in=Registration.ACTIVE).exists():
        raise services.RegistrationError("Cancel the existing test booking for this option before trying again.")
    key = uuid.uuid4()
    reg = services.register(event=slot.event, slot_key=str(slot.key), name="Sample attendee",
                            email=f"preview-{key.hex}@example.test", submission_key=key, consent=True).registration
    if reg.status != Registration.Status.CONFIRMED:
        raise services.RegistrationError("This option is full. Choose one with space.")
    # The outbox only runs after this outer transaction commits.
    reg.inbox_test = True
    reg.save(update_fields=["inbox_test"])
    return reg
