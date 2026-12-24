"""The first thing a volunteer sees after signing in: the common jobs, then what is coming up."""
from django.urls import reverse
from wagtail.admin.ui.components import Component
from wagtail.images.permissions import permission_policy

from bulletin import alerts

from . import event_desk, reading


def jobs_for(user):
    jobs = []
    events = event_desk.can_use(user)
    if events and event_desk.week_for(user):
        jobs.append(("New event", "Put it on the website and in the app, with signups if you need them",
                     "calendar", reverse("event_desk_add")))
    parent = reading.parent_for(user)
    if parent and parent.permissions_for_user(user).can_add_subpage():
        for model, title, text in (("newsletterpage", "Friday newsletter", "Write this week’s issue"),
                                   ("thoughtpage", "New article", "A longer piece for Going deeper")):
            jobs.append((title, text, "doc-full", reverse("wagtailadmin_pages:add", args=["church", model, parent.pk])
                         + "?next=" + reverse("reading_desk")))
    if permission_policy.user_has_permission(user, "add"):
        jobs.append(("Upload photos", "Add pictures to use on any page", "image", reverse("wagtailimages:add_multiple")))
    if events:
        jobs.append(("See signups", "Who is coming, and how many places are left", "group", reverse("event_desk")))
    if alerts.can_send(user):
        jobs.append(("Send an alert", "To everyone’s phone, now or later", "mobile-alt", reverse("alerts_add")))
    return [dict(zip(("title", "text", "icon", "url"), job)) for job in jobs]


class StartPanel(Component):
    name = "start"
    template_name = "church/desk/start.html"
    order = 10

    def __init__(self, request):
        self.user = request.user

    def get_context_data(self, parent_context):
        user = self.user
        return {"jobs": jobs_for(user), "coming": event_desk.event_rows(user, limit=5) if event_desk.can_use(user) else []}
