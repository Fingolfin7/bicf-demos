from django.contrib.auth.models import Permission
from django.urls import include, path, reverse
from wagtail import hooks
from wagtail.admin.menu import MenuItem

from . import alerts, desk


class AlertsMenuItem(MenuItem):
    def is_shown(self, request):
        return alerts.can_send(request.user)


@hooks.register("register_admin_urls")
def alert_urls():
    return [path("alerts/", include(desk.urlpatterns))]


@hooks.register("register_admin_menu_item")
def alerts_menu():
    return AlertsMenuItem("Alerts", reverse("alerts_index"), name="alerts", icon_name="mobile-alt", order=60)


@hooks.register("register_permissions")
def alert_permission():
    """Lets administrators tick “send alerts” for any group under Settings › Groups."""
    return Permission.objects.filter(content_type__app_label="bulletin", codename="send_alerts")
