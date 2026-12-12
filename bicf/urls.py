from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path
from django.views.generic import RedirectView
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from . import gate

urlpatterns = [
    path("healthz/", gate.health),
    path("robots.txt", gate.robots),
    path("review/", LoginView.as_view(template_name="review.html"), name="review"),
    path("logout/", LogoutView.as_view(next_page="/review/"), name="logout"),
    path("staff/", admin.site.urls),
    path("admin/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("", RedirectView.as_view(url="/admin/")),
]
