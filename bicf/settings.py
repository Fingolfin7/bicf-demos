import os
import tempfile
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent
STAGING = bool(os.getenv("RENDER")) or os.getenv("BICF_STAGING") == "1"
DEBUG = not STAGING and os.getenv("DEBUG", "1") == "1"
SECRET_KEY = os.environ["SECRET_KEY"] if STAGING else os.getenv("SECRET_KEY", "local-development-only")
HOST = os.getenv("RENDER_EXTERNAL_HOSTNAME", "localhost")
SITE_URL = "https://" + HOST if STAGING else "http://localhost:8000"
ALLOWED_HOSTS = [HOST] if STAGING else ["localhost", "127.0.0.1", "testserver"]
WAGTAILADMIN_BASE_URL = SITE_URL
WAGTAIL_SITE_NAME = "BICF"
LOGIN_URL = "/staff/login/"
LOGIN_REDIRECT_URL = "/"
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
# Password recovery (staging/recovery.py): links last 30 minutes. Wagtail's own reset pages are
# off so /password-reset/ is the only way in; signed-in password changes are unaffected.
PASSWORD_RESET_TIMEOUT = 30 * 60
WAGTAIL_PASSWORD_RESET_ENABLED = False
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
BREVO_SENDER_EMAIL = os.getenv("BREVO_SENDER_EMAIL", "")
BICF_TEST_RECIPIENT = os.getenv("BICF_TEST_RECIPIENT", "")
# Email is real: signups, updates people asked for, contact notices and password resets.
# Set BICF_LIVE_EMAIL=0 in Render to stop all of it at once.
EVENTS_LIVE_EMAIL = STAGING and os.getenv("BICF_LIVE_EMAIL", "1") == "1"
# The free Brevo plan allows 300 a day and is shared with another project, so stay well below it.
EVENTS_EMAIL_DAILY_LIMIT = int(os.getenv("BICF_EMAIL_DAILY_LIMIT", "150"))
CHURCH_FORM_NOTIFIER = "church.notify.new_entry"
# Prayer requests go to the site owner until leadership names a prayer team. BICF_PRAYER_FORM=0 closes the form.
CHURCH_CLOSED_FORMS = {"prayer"} if os.getenv("BICF_PRAYER_FORM") == "0" else set()
# Set BICF_ALWAYS_ON=1 on a paid Render plan: the site never sleeps, so no outside timer is needed.
ALWAYS_ON = os.getenv("BICF_ALWAYS_ON") == "1"
INSTALLED_APPS = [
    "staging", "events", "church", "bulletin",
    "wagtail.contrib.settings", "wagtail.contrib.redirects", "wagtail.embeds",
    "wagtail.sites", "wagtail.users", "wagtail.snippets", "wagtail.documents",
    "wagtail.images", "wagtail.search", "wagtail.admin", "wagtail",
    "modelcluster", "taggit", "django_filters",
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
]
MIDDLEWARE = [
    "bicf.gate.headers",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "bicf.gate.StagingAccess",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
]
ROOT_URLCONF = "bicf.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "church.context_processors.crossroads",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "wagtail.contrib.settings.context_processors.settings",
    ]},
}]
WSGI_APPLICATION = "bicf.wsgi.application"
if STAGING and not os.getenv("DATABASE_URL"):
    raise RuntimeError("Staging requires PostgreSQL")
DATABASES = {"default": dj_database_url.config(
    default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=60, conn_health_checks=True,
)}
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    # Web-size photos read from the database once per deploy. On the server's temporary disk, not in memory.
    "photos": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": Path(tempfile.gettempdir()) / "bicf-photos",
        "TIMEOUT": None, "OPTIONS": {"MAX_ENTRIES": 1000},
    },
}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + validator}
    for validator in ("UserAttributeSimilarityValidator", "MinimumLengthValidator",
                      "CommonPasswordValidator", "NumericPasswordValidator")
]
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Europe/Prague"
USE_I18N = USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/uploads/"
MEDIA_ROOT = BASE_DIR / "uploads"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
X_FRAME_OPTIONS = "SAMEORIGIN"
# Preserve the origin for Django's HTTPS form checks. Cross-site links send no referrer.
SECURE_REFERRER_POLICY = "same-origin"


def static_headers(headers, path, url):
    """Font files never change under the same name, so a new deploy need not send them again."""
    if url.startswith("/static/fonts/files/"):
        headers["Cache-Control"] = "public, max-age=2592000"


WHITENOISE_ADD_HEADERS_FUNCTION = static_headers
WHITENOISE_MIMETYPES = {".webmanifest": "application/manifest+json"}
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = STAGING
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
if STAGING:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 3600
    LOGGING = {
        "version": 1, "disable_existing_loggers": False,
        "handlers": {"stderr": {"class": "logging.StreamHandler", "formatter": "safe"}},
        "formatters": {"safe": {"()": "bicf.gate.SafeFormatter"}},
        "loggers": {"django": {"handlers": ["stderr"], "level": "WARNING", "propagate": False}},
    }

STORAGES = {
    "default": {"BACKEND": "staging.storage.DatabaseStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
# Phone photos are welcome as they are; church/photos.py shrinks them before they are stored.
WAGTAILIMAGES_IMAGE_FORM_BASE = "church.photos.PhotoForm"
WAGTAILIMAGES_MAX_UPLOAD_SIZE = 25 * 1024 * 1024
WAGTAILIMAGES_EXTENSIONS = ["jpg", "jpeg", "png", "webp", "gif", "heic"]
# Editors publish their own work. The approval step had no approvers and only locked pages.
WAGTAIL_WORKFLOW_ENABLED = False
WAGTAILDOCS_EXTENSIONS = ["pdf"]
WAGTAILDOCS_MAX_UPLOAD_SIZE = 5 * 1024 * 1024
WAGTAILDOCS_SERVE_METHOD = "serve_view"
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10000

