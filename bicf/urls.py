from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path
from django.views.static import serve
from django.conf import settings
from django.urls import re_path
from django.views.generic import RedirectView, TemplateView
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from staging import accounts, privacy, recovery, views
from . import gate

urlpatterns = [
    path("app/", include("bulletin.urls")),
    path("install/", TemplateView.as_view(template_name="install_page.html"), name="install"),
    # Route names below feed the staging allowlist in bicf.gate; unnamed routes stay private.
    path("crossroads/", RedirectView.as_view(url="/"), name="crossroads"),
    re_path(r"^crossroads/(?P<path>[a-zA-Z0-9][a-zA-Z0-9_/-]*)$", RedirectView.as_view(url="/%(path)s"), name="crossroads"),
    path("uploads/<path:path>", views.image, name="uploads"),
    path("tasks/tick/", views.tick, name="tick"),
    path("", include("events.urls")),
    path("sw.js", serve, {"document_root": settings.BASE_DIR / "static", "path": "js/worker.js"}, name="sw"),
    path("favicon.ico", RedirectView.as_view(url="/static/favicon.svg"), name="favicon"),
    re_path(r"^media/(?P<path>.+)$", serve, {"document_root": settings.BASE_DIR / "public/media"}),
    path("healthz/", gate.health, name="healthz"),
    path("robots.txt", gate.robots, name="robots"),
    path("review/", accounts.ReviewLoginView.as_view(), name="review"),
    path("request-access/", accounts.request_access, name="request_access"),
    path("logout/", LogoutView.as_view(next_page="/review/"), name="logout"),
    # Password recovery. These are the only reset routes: Wagtail's are disabled in settings.
    path("password-reset/", recovery.request_reset, name="recovery_request"),
    path("password-reset/sent/", recovery.sent, name="recovery_sent"),
    path("password-reset/done/", recovery.complete, name="recovery_complete"),
    path("password-reset/<uidb64>/<token>/", recovery.confirm, name="recovery_confirm"),
    path("staff/privacy/", privacy.desk, name="privacy_desk"),
    path("staff/retention/", views.retention_dashboard, name="retention_dashboard"),
    path("staff/test-email/", views.test_email, name="test_email"),
    path("staff/", admin.site.urls),
    path("admin/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("", include("wagtail.urls")),
]



