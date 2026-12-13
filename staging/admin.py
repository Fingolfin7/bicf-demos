from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.template import engines

from . import accounts
from .models import PendingRequest

IDENTITY_NOTE = ("Anyone can request an account with any email address, and no email is sent to check it. "
                 "Before approving, confirm who the person is outside this website, for example in person "
                 "or by calling a phone number you already know, and that they need this role.")

CONFIRM = """{% extends "admin/base_site.html" %}
{% block breadcrumbs %}<div class="breadcrumbs"><a href="{% url 'admin:index' %}">Home</a>
&rsaquo; <a href="{% url 'admin:staging_pendingrequest_changelist' %}">Account requests</a> &rsaquo; {{ title }}</div>{% endblock %}
{% block content %}
<form method="post">{% csrf_token %}
  {% if role %}
  <p><strong>Check identity first.</strong> {{ identity_note }}</p>
  <p>Approving gives this account the <strong>{{ role }}</strong> group only, then turns it on.
     It does not make the account staff or superuser.</p>
  {% else %}
  <p>Rejecting deletes each untouched requested account. Accounts that have changed since the request keep
     their account; only the request is removed.</p>
  {% endif %}
  <ul>{% for item in items %}<li><strong>{{ item.user.email }}</strong>, requested {{ item.created_at }} · Reference <strong>{{ item.reference }}</strong></li>{% endfor %}</ul>
  {% if role %}
  <p><label><input type="checkbox" name="identity_checked" value="yes" required>
     I have confirmed this person's identity, matched the reference they gave me and checked they need the {{ role }} role.</label></p>
  {% endif %}
  <input type="hidden" name="action" value="{{ action }}">
  {% for item in items %}<input type="hidden" name="_selected_action" value="{{ item.pk }}">{% endfor %}
  <input type="hidden" name="confirm" value="yes">
  <input type="submit" value="{{ button }}">
  <a href="{% url 'admin:staging_pendingrequest_changelist' %}" class="button cancel-link">Cancel</a>
</form>
{% endblock %}"""


@admin.register(PendingRequest)
class PendingRequestAdmin(admin.ModelAdmin):
    list_display = ("email", "created_at")
    list_select_related = ("user",)
    search_fields = ("user__email",)
    actions = ["approve_editor", "approve_organizer", "reject_requests"]

    # Superusers only, view-only rows; changes happen through the actions below.
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        return super().get_actions(request) if self.has_module_permission(request) else {}

    def changelist_view(self, request, extra_context=None):
        extra_context = {"title": "Account requests", "subtitle": "Check identity before approving. " + IDENTITY_NOTE,
                         **(extra_context or {})}
        return super().changelist_view(request, extra_context)

    @admin.display(description="Email", ordering="user__email")
    def email(self, obj):
        return obj.user.email

    def _confirm(self, request, items, action, title, button, role=None):
        context = {**self.admin_site.each_context(request), "opts": self.model._meta, "title": title,
                   "items": items, "action": action, "button": button, "role": role,
                   "identity_note": IDENTITY_NOTE}
        return HttpResponse(engines["django"].from_string(CONFIRM).render(context, request))

    def _approve(self, request, queryset, role_key, action):
        if not request.user.is_superuser:
            raise PermissionDenied
        role = accounts.ROLES[role_key]
        items = list(queryset.select_related("user")[:2])
        if len(items) != 1:
            self.message_user(request, "Approve one request at a time so each person's identity is checked.",
                              messages.ERROR)
            return None
        if request.POST.get("confirm") != "yes":
            return self._confirm(request, items, action, f"Approve as {role}", f"Approve as {role}", role)
        if request.POST.get("identity_checked") != "yes":
            self.message_user(request, "Confirm the person's identity before approving. Nothing was changed.",
                              messages.ERROR)
            return None
        try:
            user = accounts.approve(items[0].pk, role)
        except accounts.ApprovalError as error:
            self.message_user(request, str(error), messages.ERROR)
            return None
        self.log_change(request, user, f"Approved account request with identity checked; added to {role}.")
        self.message_user(request, f"{user.email} can now sign in as {role}.", messages.SUCCESS)
        return None

    @admin.action(description="Approve one as Editor (identity checked)")
    def approve_editor(self, request, queryset):
        return self._approve(request, queryset, "editor", "approve_editor")

    @admin.action(description="Approve one as Event organizer (identity checked)")
    def approve_organizer(self, request, queryset):
        return self._approve(request, queryset, "organizer", "approve_organizer")

    @admin.action(description="Reject selected requests")
    def reject_requests(self, request, queryset):
        if not request.user.is_superuser:
            raise PermissionDenied
        items = list(queryset.select_related("user"))
        if request.POST.get("confirm") != "yes":
            return self._confirm(request, items, "reject_requests", "Reject account requests", "Reject")
        deleted = kept = 0
        for item in items:
            try:
                if accounts.reject(item.pk):
                    deleted += 1
                else:
                    kept += 1
            except accounts.ApprovalError:
                continue
        text = f"Rejected {deleted} request(s) and deleted their inactive accounts."
        if kept:
            text += f" {kept} account(s) had changed since the request, so only the request was removed."
        self.message_user(request, text, messages.SUCCESS)
        return None
