"""Password recovery for volunteer accounts at /password-reset/.

* Anyone can ask for a link. The response is identical whether or not an account exists, and
  the request view never looks accounts up: it only rate limits and hands a normalized email to
  staging.recovery_mail.queue_reset, which decides (via eligible_user) whether to send anything.
* Links use Django's default token generator, so they expire after PASSWORD_RESET_TIMEOUT
  (30 minutes) and stop working once the password changes (single use).
* PasswordResetConfirmView moves the token out of the URL into the session before showing the
  form, and eligibility is checked again on every confirmation request and just before saving.
* Changing the password changes the session hash, so every existing session for the account is
  signed out. Nobody is signed in automatically, and no flags, groups or permissions change.
"""

import logging

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, PasswordResetConfirmView
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from bicf.gate import too_many
from events import inbox

from .accounts import normalize_email
from .models import PendingRequest

logger = logging.getLogger(__name__)

EMAIL_MAX = 254
# Links queued per address, and for everyone together, per window. Over the limit nothing is
# queued but the visitor sees the same page as always.
EMAIL_LIMIT, EMAIL_WINDOW = 3, 60 * 60
QUEUE_LIMIT, QUEUE_WINDOW = 30, 60 * 60


# ---------------------------------------------------------------- eligibility

def eligible_user(email):
    """The one account this address may reset, or None.

    Only a single active volunteer account whose own email field is this address qualifies.
    Ambiguous addresses (duplicate emails, or an email equal to another account's username),
    inactive or pending accounts and unusable passwords never qualify. For privileged
    accounts only the verified staging owner can use this flow.
    """
    email = normalize_email(email)
    if not email or len(email) > EMAIL_MAX or "@" not in email:
        return None
    matches = list(get_user_model()._default_manager
                   .filter(Q(email__iexact=email) | Q(username__iexact=email))[:2])
    if len(matches) != 1:
        return None
    user = matches[0]
    if normalize_email(user.email) != email:
        return None  # matched by username only
    if not user.is_active or not user.has_usable_password():
        return None
    if (user.is_staff or user.is_superuser) and not inbox.allowed(user):
        return None
    if PendingRequest.objects.filter(user_id=user.pk).exists():
        return None
    return user


def queue_reset(email):
    """Hand the normalized address to the mail side. Failures never change the response."""
    try:
        from .recovery_mail import queue_reset as queue
        queue(email)
    except Exception as error:  # noqa: BLE001 - keep responses uniform; log without the address
        logger.error("Password reset could not be queued (%s)", type(error).__name__)


def _rate_limited(email):
    digest = salted_hmac("bicf.recovery.rate", email).hexdigest()
    return (too_many("recovery:email:" + digest, EMAIL_LIMIT, EMAIL_WINDOW)
            or too_many("recovery:queue", QUEUE_LIMIT, QUEUE_WINDOW))


# ---------------------------------------------------------------- request

class RecoveryRequestForm(forms.Form):
    email = forms.EmailField(max_length=EMAIL_MAX, widget=forms.EmailInput(attrs={
        "autocomplete": "email", "inputmode": "email", "spellcheck": "false", "autocapitalize": "none"}))


@csrf_protect
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def request_reset(request):
    form = RecoveryRequestForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        email = normalize_email(form.cleaned_data["email"])
        if not _rate_limited(email):
            queue_reset(email)
        return redirect("recovery_sent")
    return render(request, "recovery/request.html", {"form": form})


@never_cache
@require_http_methods(["GET", "HEAD"])
def sent(request):
    return render(request, "recovery/sent.html")


@never_cache
@require_http_methods(["GET", "HEAD"])
def complete(request):
    return render(request, "recovery/complete.html")


# ---------------------------------------------------------------- confirm

class RecoveryPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("new_password1", "new_password2"):
            self.fields[name].widget.attrs["autocomplete"] = "new-password"


class RecoveryConfirmView(PasswordResetConfirmView):
    form_class = RecoveryPasswordForm
    post_reset_login = False
    success_url = reverse_lazy("recovery_complete")
    template_name = "recovery/confirm.html"

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        if user is None:
            return None
        current = eligible_user(user.email)
        return current if current is not None and current.pk == user.pk else None

    def get_template_names(self):
        return [self.template_name if self.validlink else "recovery/invalid.html"]

    def form_valid(self, form):
        with transaction.atomic():
            fresh = (get_user_model()._default_manager.select_for_update()
                     .filter(pk=self.user.pk).first())
            current = eligible_user(fresh.email) if fresh else None
            token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
            if (current is None or current.pk != fresh.pk
                    or not self.token_generator.check_token(fresh, token)):
                self.request.session.pop(INTERNAL_RESET_SESSION_TOKEN, None)
                self.validlink = False
                return self.render_to_response(self.get_context_data())
            form.user = fresh
            return super().form_valid(form)


confirm = RecoveryConfirmView.as_view()
