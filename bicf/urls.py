from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path
from django.views.static import serve
from django.conf import settings
from django.urls import re_path
from django.views.generic import RedirectView, TemplateView
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from staging import views
from . import gate

urlpatterns = [
    path("install/", TemplateView.as_view(template_name="install_page.html"), name="install"),
    path("crossroads/", RedirectView.as_view(url="/")),
    re_path(r"^crossroads/(?P<path>[a-zA-Z0-9][a-zA-Z0-9_/-]*)$", RedirectView.as_view(url="/%(path)s")),
    path("uploads/<path:path>", views.image),
    path("tasks/tick/", views.tick),
    path("", include("events.urls")),
    path("sw.js", serve, {"document_root": settings.BASE_DIR / "static", "path": "js/worker.js"}),
    path("favicon.ico", RedirectView.as_view(url="/static/favicon.svg")),
    re_path(r"^media/(?P<path>.+)$", serve, {"document_root": settings.BASE_DIR / "public/media"}),
    path("healthz/", gate.health),
    path("robots.txt", gate.robots),
    path("review/", LoginView.as_view(template_name="review.html"), name="review"),
    path("logout/", LogoutView.as_view(next_page="/review/"), name="logout"),
    path("staff/", admin.site.urls),
    path("admin/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("", include("wagtail.urls")),
]



