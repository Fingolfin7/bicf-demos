import logging

from django.conf import settings
from django.core.cache import cache

from django.db import connection
from django.http import HttpResponse


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return f"{record.levelname} {record.name} {getattr(record, 'status_code', '')}"


def headers(get_response):
    def middleware(request):
        response = get_response(request)
        response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        if not request.path.startswith("/static/"):
            response["Cache-Control"] = "private, no-store"
        return response
    return middleware


# Staging gate. Anything not listed here requires a signed-in session, so new
# routes stay private by default. Names are resolved URL view names.
OPEN_VIEWS = frozenset({"review", "request_access", "logout", "tick"})  # any method; views do their own checks
PUBLIC_VIEWS = frozenset({  # visitor reads only
    "wagtail_serve", "install", "crossroads", "sw", "favicon", "healthz", "robots",
    "events:signup", "events:calendar", "events:availability",
})
READ_METHODS = frozenset({"GET", "HEAD"})


def is_public(request, match):
    name = match.view_name if match else None
    if name in OPEN_VIEWS:
        return True
    if request.method not in READ_METHODS:
        return False
    if name in PUBLIC_VIEWS:
        return True
    return name == "uploads" and match.kwargs.get("path", "").startswith("images/")


def too_many(key, limit, window=60):
    """Fixed one-minute window shared by all clients."""
    if cache.add(key, 1, window):
        return False
    try:
        return cache.incr(key) > limit
    except ValueError:  # expired between add and incr
        cache.add(key, 1, window)
        return False


class StagingAccess:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            if settings.STAGING and request.path == "/review/" and too_many("review:tries", 30):
                return HttpResponse("Please wait a minute and try again.", status=429)
            # Account requests create rows, so they are throttled everywhere, not just on staging.
            if request.path == "/request-access/" and too_many("request-access:tries", 10):
                return HttpResponse("Please wait a minute and try again.", status=429)
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not settings.STAGING or request.user.is_authenticated:
            return None
        if is_public(request, getattr(request, "resolver_match", None)):
            return None
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.path, login_url="/review/")


def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return HttpResponse("ok", content_type="text/plain")


def robots(request):
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")



