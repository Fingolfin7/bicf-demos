from django import forms
from django.contrib import admin, messages
from django.db.models import Q
from django.forms.models import BaseInlineFormSet
from django.urls import reverse
from django.utils.html import format_html

from . import notifications, services
from .models import Event, Notification, Registration, Slot

RESERVED_SLUGS = {"cancel", "offer"}


class SlotFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        for form in self.forms:
            if not getattr(form, "cleaned_data", None) or not form.instance.pk:
                continue
            slot = Slot.objects.select_for_update().get(pk=form.instance.pk)
            held = services.held_count(slot)
            if form.cleaned_data.get("capacity", held) < held:
                raise forms.ValidationError("Capacity cannot be lower than confirmed and offered places.")
            if form.cleaned_data.get("DELETE") and slot.registrations.exists():
                raise forms.ValidationError(
                    f'"{form.instance.label}" already has signups and cannot be deleted. '
                    "Untick “Is active” to hide it instead."
                )


class SlotInline(admin.TabularInline):
    model = Slot
    formset = SlotFormSet
    extra = 1
    fields = ("position", "label", "note", "capacity", "waitlist_enabled", "is_active", "key")
    readonly_fields = ("key",)
    ordering = ("position", "id")


class EventForm(forms.ModelForm):
    class Meta:
        model = Event
        fields = "__all__"

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        if self.instance.pk and slug != self.instance.slug:
            raise forms.ValidationError("Keep the original address so attached pages and receipts still work.")
        if slug in RESERVED_SLUGS:
            raise forms.ValidationError("This address is reserved. Please choose another slug.")
        return slug

    def clean(self):
        data = super().clean()
        start, end = data.get("starts_at"), data.get("ends_at")
        if start and end and end < start:
            self.add_error("ends_at", "The end must be after the start.")
        if start and data.get("registration_closes_at") and data["registration_closes_at"] > start:
            self.add_error("registration_closes_at", "Registration must close by the event start.")
        return data


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    form = EventForm
    inlines = [SlotInline]
    list_display = ("title", "starts_at", "status", "is_published", "is_sample", "attendee_link")
    list_filter = ("status", "is_published", "is_sample")
    search_fields = ("title", "slug")
    prepopulated_fields = {"slug": ("title",)}
    date_hierarchy = "starts_at"
    fieldsets = (
        (None, {"fields": ("title", "slug", "status", "is_published", "is_sample")}),
        ("When and where", {"fields": ("starts_at", "ends_at", "all_day", "time_note", "location",
                                       "registration_closes_at"),
                            "description": "Times are in Prague time. Changes queue simulated email notices."}),
        ("Text", {"fields": ("summary", "intro", "description", "image")}),
    )

    def get_fieldsets(self, request, obj=None):
        fields = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return (*fields, ("Privacy and attendee access", {
                "fields": ("sensitive", "organizers", "privacy_purpose", "retention_days")}))
        return fields

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "organizers":
            from django.contrib.auth import get_user_model
            kwargs["queryset"] = get_user_model().objects.filter(
                Q(groups__permissions__codename="view_attendees") |
                Q(user_permissions__codename="view_attendees") |
                Q(assigned_sheets__isnull=False)
            ).distinct()
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    @admin.display(description="Attendees")
    def attendee_link(self, obj):
        return format_html('<a href="{}">Attendee list</a>', reverse("events:organizer_event", args=[obj.slug]))

    def save_model(self, request, obj, form, change):
        previous = Event.objects.filter(pk=obj.pk).values_list("status", flat=True).first() if change else None
        super().save_model(request, obj, form, change)
        # ModelAdmin instances are shared between threads; keep per-request state on the request.
        request._events_pending_update = (change, list(form.changed_data), previous)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        event = form.instance
        # Capacity may have grown: offer places to waitlisted people.
        for slot in event.slots.all():
            services.refresh_slot(slot.pk)
        was_change, changed, previous = getattr(request, "_events_pending_update", (False, [], None))
        if was_change:
            count = services.notify_event_update(event, changed, previous)
            if count:
                messages.info(request, f"{count} simulated change notices queued.")


class ScopedAttendeeAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        from .views import organizer_events_for
        qs = super().get_queryset(request)
        if not request.user.has_perm("events.view_attendees"):
            return qs.none()
        return qs.filter(event__in=organizer_events_for(request.user))


@admin.register(Registration)
class RegistrationAdmin(ScopedAttendeeAdmin):
    list_display = ("name", "email", "event", "slot", "status", "created_at")
    list_filter = ("status", "event")
    search_fields = ("name", "email")
    readonly_fields = ("public_id", "event", "slot", "status", "submission_key", "created_at", "updated_at",
                       "confirmed_at", "offered_at", "offer_expires_at", "canceled_at", "consent", "consent_at",
                       "consent_wording", "notice_version", "notice_text")
    fields = ("name", "email", "phone", "notes") + readonly_fields
    actions = ["cancel_selected"]

    def has_add_permission(self, request):
        return False  # registrations go through the signup rules

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    @admin.action(description="Cancel selected registrations (releases places, emails people)",
                  permissions=["change"])
    def cancel_selected(self, request, queryset):
        count = sum(1 for reg in queryset if services.cancel(reg))
        self.message_user(request, f"Canceled {count} registration(s).")


@admin.register(Notification)
class NotificationAdmin(ScopedAttendeeAdmin):
    list_display = ("kind", "status", "event", "attempts", "created_at", "sent_at", "short_error")
    list_filter = ("status", "kind", "event")
    search_fields = ("to_email",)
    readonly_fields = [f.name for f in Notification._meta.fields]
    actions = ["retry_failed"]

    def has_add_permission(self, request):
        return False

    @admin.display(description="Error")
    def short_error(self, obj):
        return (obj.last_error or "")[:80]

    @admin.action(description="Retry failed emails", permissions=["change"])
    def retry_failed(self, request, queryset):
        count = notifications.retry(queryset)
        self.message_user(request, f"{count} email(s) queued for retry.", messages.SUCCESS)
