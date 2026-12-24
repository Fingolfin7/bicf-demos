import logging
import re

from django.conf import settings
from django.core.cache import cache

from django.db import connection
from django.http import HttpResponse, HttpResponseNotFound


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return f"{record.levelname} {record.name} {getattr(record, 'status_code', '')}"


# Addresses only break-in scanners ask for. Answering them here keeps the sleeping database asleep.
SCANNERS = re.compile(r"/\.(?!well-known/)|\.(php\d?|aspx?|jsp|cgi)(/|$)|^/wp-(admin|includes|json)(/|$)", re.I)


def headers(get_response):
    def middleware(request):
        if SCANNERS.search(request.path):
            response = HttpResponseNotFound("Not found", content_type="text/plain")
        else:
            response = get_response(request)
        response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        if request.path.startswith("/signup/"):
            response["Referrer-Policy"] = "origin"
        if request.path.startswith("/password-reset/"):
            # Never send reset URLs to other sites, whatever the global default becomes.
            # (no-referrer would make browsers send "Origin: null" and fail Django's CSRF check.)
            response["Referrer-Policy"] = "same-origin"
        # Only the photo view may choose its own caching (staging.views.image).
        photo = request.path.startswith("/uploads/images/") and response.has_header("Cache-Control")
        if not photo and not request.path.startswith("/static/"):
            response["Cache-Control"] = "private, no-store"
        return response
    return middleware


# Staging gate. Anything not listed here requires a signed-in session, so new
# routes stay private by default. Names are resolved URL view names.
OPEN_VIEWS = frozenset({  # any method; views do their own checks
    "review", "request_access", "logout", "tick",
    "recovery_request", "recovery_sent", "recovery_confirm", "recovery_complete",
})
PUBLIC_VIEWS = frozenset({  # visitor reads only
    "bulletin:home", "bulletin:calendar", "bulletin:groups", "bulletin:updates",
    "bulletin:latest", "bulletin:details", "bulletin:unsubscribe", "bulletin:confirm",
    "bulletin:reading", "bulletin:story",
    "wagtail_serve", "install", "crossroads", "sw", "favicon", "healthz", "robots",
    "events:signup", "events:calendar", "events:availability", "events:thanks",
    "events:cancel", "events:offer",
})
READ_METHODS = frozenset({"GET", "HEAD"})
RESET_POSTS = 20  # per minute, all clients together


def has_form(path):
    """Only pages with the contact form or prayer box take visitor input."""
    from church.models import StandardPage
    return StandardPage.objects.live().filter(slug=path.strip("/").split("/")[-1]).exclude(form="").exists()


def is_public(request, match):
    name = match.view_name if match else None
    if name in OPEN_VIEWS:
        return True
    if request.method == "POST" and name in {"bulletin:details", "bulletin:unsubscribe", "bulletin:confirm"}:
        return True
    if request.method == "POST" and name == "wagtail_serve":
        return has_form(request.path)
    if request.method == "POST" and name in {"events:signup", "events:cancel", "events:offer", "bulletin:device"}:
        # CSRF runs first. The management views additionally verify a purpose-specific signature.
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
            # Recovery requests and new-password submissions, everywhere. Per-address limits
            # live in staging.recovery and never change the visible response.
            if request.path.startswith("/password-reset/") and too_many("password-reset:tries", RESET_POSTS):
                return HttpResponse("Please wait a minute and try again.", status=429)
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method == "POST" and request.resolver_match.view_name == "events:signup":
            # Bound anonymous test writes even when bots reset their cookies.
            if too_many("signup:all", 90):
                return HttpResponse("Please wait a minute and try again.", status=429)
        if request.method == "POST" and request.resolver_match.view_name == "wagtail_serve":
            if too_many("church-form:all", 20):  # contact form
                return HttpResponse("Please wait a minute and try again.", status=429)
        # Public first: looking up the visitor would read the database.
        if not settings.STAGING or is_public(request, getattr(request, "resolver_match", None)):
            return None
        if request.user.is_authenticated:
            return None
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.path, login_url="/review/")


def health(request):
    """Render calls this constantly, so it leaves the database asleep. ?db=1 checks the database too."""
    if request.GET.get("db"):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    return HttpResponse("ok", content_type="text/plain")


def robots(request):
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")



