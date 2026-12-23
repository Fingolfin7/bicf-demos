from django import forms
from django.contrib import admin
from django.db import transaction

from . import mail, push
from .models import Announcement, Device, GroupSignup, Sunday


@admin.register(Sunday)
class SundayAdmin(admin.ModelAdmin):
    list_display = ("date", "topic", "speaker", "sample")
    ordering = ("-date",)


admin.site.register(GroupSignup)


class PublishForm(forms.ModelForm):
    alert = forms.BooleanField(required=False, label="Also send a phone notification",
                               help_text="The title and message may appear on locked screens.")
    email = forms.BooleanField(required=False, label="Also email subscribers",
                               help_text="Linked events use event preferences. Other posts use church news. "
                                         "Only the opted-in verified owner receives real staging email. "
                                         "Other subscribers get a sandbox preview.")
    confirm = forms.BooleanField(label="Publish this public announcement to everyone in the app")

    class Meta:
        model = Announcement
        fields = ["title", "message", "event"]
        widgets = {"message": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["alert"].label += f" ({Device.objects.count()} subscribed devices)"


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    form = PublishForm
    list_display = ("title", "published", "delivery", "email_delivery")
    fields = ("title", "message", "event", "alert", "email", "confirm")

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def get_fields(self, request, obj=None):
        return ("title", "message", "event", "published", "delivery", "email_delivery") if obj else self.fields

    def save_model(self, request, obj, form, change):
        if form.cleaned_data["alert"]:
            obj.delivery = "Sending…"
        if form.cleaned_data["email"]:
            obj.email_delivery = "Sending…"
        super().save_model(request, obj, form, change)
        if form.cleaned_data["alert"]:
            transaction.on_commit(lambda: push.executor.submit(push.broadcast, obj.pk))
        if form.cleaned_data["email"]:
            transaction.on_commit(lambda: mail.executor.submit(mail.broadcast, obj.pk))
