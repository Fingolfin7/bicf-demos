from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import include, path, reverse
from django.utils.safestring import mark_safe
from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet, SnippetViewSetGroup

from .models import ContactMessage, Group, HomePage, PrayerRequest
from . import event_desk, home_panel, reading


def editable_home(request):
    page = HomePage.objects.only("id", "path", "owner_id", "depth", "content_type_id").first()
    if page and page.permissions_for_user(request.user).can_edit():
        return page


class HighlightMenu(MenuItem):
    def is_shown(self, request):
        return bool(editable_home(request))


def app_highlights(request):
    page = editable_home(request)
    if not page:
        raise PermissionDenied
    return redirect(reverse("wagtailadmin_pages:edit", args=[page.pk]) + "#tab-app_highlights")


@hooks.register("register_admin_menu_item")
def highlights_menu():
    return HighlightMenu("App highlights", reverse("app_highlights"), icon_name="image", order=216)


@hooks.register("register_admin_urls")
def reading_urls():
    return [path("reading/", reading.desk, name="reading_desk"),
            path("app-highlights/", app_highlights, name="app_highlights")]


@hooks.register("register_admin_menu_item")
def reading_menu():
    return reading.ReadingMenu("Articles & newsletters", reverse("reading_desk"), icon_name="doc-full", order=215)


class EventsMenuItem(MenuItem):
    def is_shown(self, request):
        return event_desk.can_use(request.user)


@hooks.register("register_admin_urls")
def event_urls():
    return [path("events/", include(event_desk.urlpatterns))]


@hooks.register("register_admin_menu_item")
def events_menu():
    return EventsMenuItem("Events", reverse("event_desk"), name="events", icon_name="calendar", order=50)


@hooks.register("construct_homepage_panels")
def start_panel(request, panels):
    panels.insert(0, home_panel.StartPanel(request))


@hooks.register("construct_page_action_menu")
def publish_first(menu_items, request, context):
    """Publish is the main button for people who may publish; "Save draft" stays beside it."""
    menu_items.sort(key=lambda item: item.name != "action-publish")


@hooks.register("insert_global_admin_js")
def keep_typed_dates():
    # Otherwise the pop-up calendar silently swaps a date it can't read for today's.
    return mark_safe("<script>jQuery.fn.datetimepicker.defaults.validateOnBlur = false;</script>")


class GroupViewSet(SnippetViewSet):
    model = Group
    icon = "group"
    menu_label = "Weekly groups"
    menu_order = 200
    add_to_admin_menu = True
    list_display = ["name", "day", "time", "place"]
    list_filter = ["day"]
    search_fields = ["name", "place", "audience"]
    ordering = ["sort_order", "name"]


class ContactMessageViewSet(SnippetViewSet):
    """Read in the admin by people with 'view contact message' permission."""

    model = ContactMessage
    icon = "mail"
    menu_label = "Contact messages"
    list_display = ["topic", "name", "email", "created_at"]
    list_filter = ["topic"]
    inspect_view_enabled = True
    inspect_view_fields = ["created_at", "name", "email", "topic", "message", "page"]
    ordering = ["-created_at"]


class PrayerRequestViewSet(SnippetViewSet):
    """Visible only to the prayer team ('view prayer request' permission)."""

    model = PrayerRequest
    icon = "help"
    menu_label = "Prayer requests"
    list_display = ["__str__", "name", "created_at"]
    inspect_view_enabled = True
    inspect_view_fields = ["created_at", "request", "name", "email", "page"]
    ordering = ["-created_at"]


class InboxGroup(SnippetViewSetGroup):
    items = (ContactMessageViewSet, PrayerRequestViewSet)
    menu_icon = "mail"
    menu_label = "Inbox"
    menu_name = "inbox"
    menu_order = 210


register_snippet(GroupViewSet)
register_snippet(InboxGroup)
