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


def restrict(get_response):
    from django.contrib.auth.views import redirect_to_login

    def middleware(request):
        if settings.STAGING and request.path == "/review/" and request.method == "POST":
            key = "review:tries"
            if not cache.add(key, 1, 60) and cache.incr(key) > 30:
                return HttpResponse("Please wait a minute and try again.", status=429)
        if (settings.STAGING and request.path not in {
            "/healthz/", "/robots.txt", "/tasks/tick/", "/sw.js", "/review/", "/logout/",
        } and not request.user.is_authenticated):
            return redirect_to_login(request.path, login_url="/review/")
        return get_response(request)
    return middleware


def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return HttpResponse("ok", content_type="text/plain")


def robots(request):
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")



