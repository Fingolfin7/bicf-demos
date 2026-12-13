from django.urls import include, path, reverse
from wagtail import hooks
from wagtail.admin.menu import MenuItem

from . import builder


class SignupSheetsMenuItem(MenuItem):
    def is_shown(self, request):
        return builder.can_build(request.user)


@hooks.register("register_admin_urls")
def register_signup_sheet_urls():
    return [path("signup-sheets/", include(builder.urlpatterns))]


@hooks.register("register_admin_menu_item")
def register_signup_sheets_menu_item():
    return SignupSheetsMenuItem("Signup sheets", reverse("signup_sheets_index"), name="signup-sheets",
                                icon_name="form", order=220)
