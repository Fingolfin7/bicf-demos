from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet, SnippetViewSetGroup

from .models import ContactMessage, Group, PrayerRequest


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
