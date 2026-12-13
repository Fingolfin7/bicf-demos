"""Editor onboarding: email sign-in at /review/, public access requests, superuser approval.

* Sign-in uses Django's LoginView and AuthenticationForm with the default ModelBackend.
  The form turns an email address into exactly one username, or refuses when the
  address is ambiguous, so a collision can never sign someone into the wrong account.
* /request-access/ creates an inactive account with no staff flag, groups or permissions.
  Duplicates get the same response as new requests and never touch the existing account.
* Only superusers approve, one request at a time, in /staff/ (see staging/admin.py).
  Approval adds exactly one existing role group and then activates the account.
"""

import secrets
from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .models import PendingRequest

# Approvable roles. Both groups already exist via setup_church_roles / setup_event_groups;
# approval never creates groups or grants anything else.
ROLES = {"editor": "Editors", "organizer": "Event organizers"}

# Never send people back to an account page after signing in.
NO_RETURN = ("/review/", "/request-access/", "/logout/", "/password-reset/")
EMAIL_MAX = 150  # new accounts use the email as their username


def normalize_email(value):
    return (value or "").strip().lower()


# ---------------------------------------------------------------- sign in

class EmailAuthenticationForm(AuthenticationForm):
    """Email first; existing admin usernames keep working. Field names stay username/password."""

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "That email and password didn't match an active account. "
                         "New accounts can sign in once an administrator approves them.",
    }

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        field = self.fields["username"]
        field.label = "Email"
        field.max_length = 254
        field.widget.attrs.update({"maxlength": 254, "inputmode": "email", "autocomplete": "username",
                                   "spellcheck": "false"})
        field.help_text = "Staff with an older username can enter that instead."

    def clean(self):
        identifier = (self.cleaned_data.get("username") or "").strip()
        password = self.cleaned_data.get("password")
        if identifier and password and "@" in identifier:
            matches = list(
                get_user_model()._default_manager
                .filter(Q(email__iexact=identifier) | Q(username__iexact=identifier))
                .values_list("username", flat=True)[:2]
            )
            if len(matches) > 1:
                make_password(password)  # same work as a real attempt
                raise self.get_invalid_login_error()
            if matches:
                self.cleaned_data["username"] = matches[0]
        return super().clean()


def default_destination(user):
    if user.has_perm("wagtailadmin.access_admin"):
        return "/admin/"
    if user.has_perm("events.view_attendees"):
        return "/organizer/events/"
    if user.is_staff:
        return "/staff/"
    return "/"


class ReviewLoginView(LoginView):
    template_name = "review.html"
    authentication_form = EmailAuthenticationForm

    def get_redirect_url(self):
        url = super().get_redirect_url()  # "" unless same-host and safe
        if url and url.split("?", 1)[0].startswith(NO_RETURN):
            return ""
        return url

    def get_default_redirect_url(self):
        return default_destination(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["approvals_url"] = reverse("admin:staging_pendingrequest_changelist")
        context["pending_count"] = (PendingRequest.objects.count()
                                    if self.request.user.is_superuser else None)
        return context


# ---------------------------------------------------------------- request access

class RequestAccessForm(forms.Form):
    email = forms.EmailField(max_length=EMAIL_MAX, widget=forms.EmailInput(
        attrs={"autocomplete": "email", "spellcheck": "false"}))
    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "new-password"}),
        help_text="At least 8 characters. Avoid common passwords, all-number passwords and anything like your email.")
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "new-password"}))

    def clean_email(self):
        email = normalize_email(self.cleaned_data["email"])
        try:
            UnicodeUsernameValidator()(email)
        except ValidationError:
            raise ValidationError("Please use an address with only letters, numbers and @ . + - _")
        return email

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two passwords don't match.")
        elif p2:
            email = data.get("email", "")
            probe = get_user_model()(username=email, email=email)
            try:
                password_validation.validate_password(p2, probe)
            except ValidationError as error:
                self.add_error("password1", error)
        return data


def _account_exists(email):
    return get_user_model()._default_manager.filter(
        Q(username__iexact=email) | Q(email__iexact=email)).exists()


def create_request(email, password):
    """Return the pending request for a new inactive account. Returns None for duplicates.

    Existing accounts are never modified, and the caller cannot tell the cases apart.
    """
    if _account_exists(email):
        make_password(password)  # keep timing similar to a real signup
        return None
    try:
        with transaction.atomic():
            user = get_user_model()._default_manager.create_user(
                username=email, email=email, password=password, is_active=False)
            pending = PendingRequest.objects.create(user=user)
    except IntegrityError:  # a parallel request for the same address won
        return None
    return pending


@sensitive_post_parameters("password1", "password2")
@csrf_protect
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def request_access(request):
    form = RequestAccessForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        pending = create_request(form.cleaned_data["email"], form.cleaned_data["password1"])
        # A duplicate submission must never reveal an existing request's reference.
        request.session["request_ref"] = pending.reference if pending else secrets.token_hex(4).upper()
        return redirect(reverse("request_access") + "?sent=1")
    return render(request, "request_access.html", {
        "form": form, "reference": request.session.get("request_ref") if request.GET.get("sent") == "1" and request.method != "POST" else None,
    })


# ---------------------------------------------------------------- approval

class ApprovalError(Exception):
    pass


def request_problem(pending, user):
    """Why this account is not a fresh, untouched request (None if it is)."""
    if user.is_active:
        return "This account is already active."
    if user.is_staff or user.is_superuser:
        return "This account has staff or superuser flags."
    if user.last_login is not None:
        return "This account has signed in before, so it is an older deactivated account."
    if not user.has_usable_password():
        return "This account has no usable password."
    if user.groups.exists() or user.user_permissions.exists():
        return "This account already has groups or permissions."
    if user.assigned_sheets.exists() or user.first_name or user.last_name or user.username != user.email:
        return "This account has been edited or assigned to a sheet."
    if abs(pending.created_at - user.date_joined) > timedelta(minutes=1):
        return "This account existed before the request was made."
    return None


def _lock(pending_id):
    pending = PendingRequest.objects.select_for_update().filter(pk=pending_id).first()
    if pending is None:
        raise ApprovalError("This request was already handled.")
    user = get_user_model()._default_manager.select_for_update().get(pk=pending.user_id)
    return pending, user


@transaction.atomic
def approve(pending_id, group_name):
    """Add exactly one existing role group, then activate. All or nothing."""
    if group_name not in ROLES.values():
        raise ApprovalError("Unknown role.")
    pending, user = _lock(pending_id)
    problem = request_problem(pending, user)
    if problem:
        raise ApprovalError(problem + " Nothing was changed.")
    group = Group.objects.filter(name=group_name).first()
    if group is None:
        raise ApprovalError(f"The “{group_name}” group doesn't exist yet. Run setup_church_roles "
                            "and setup_event_groups first. Nothing was changed.")
    user.groups.add(group)
    user.is_active = True
    user.save(update_fields=["is_active"])
    pending.delete()
    return user


@transaction.atomic
def reject(pending_id):
    """Delete an untouched requested account. Anything else keeps its account; only the request goes."""
    pending, user = _lock(pending_id)
    if request_problem(pending, user):
        pending.delete()
        return False
    user.delete()  # cascades to the request
    return True
