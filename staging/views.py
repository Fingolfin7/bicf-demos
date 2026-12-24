import hashlib
from datetime import timedelta

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth.decorators import user_passes_test
from django.core.cache import caches
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.cache import get_conditional_response
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from wagtail.images import get_image_model
from wagtail.models import Page, ReferenceIndex, Site

from church.templatetags.crossroads_tags import PHOTO_SIZES

from .models import PrivacyLog, Scheduler, Upload


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def test_email(request):
    from events import inbox, services
    from events.models import Notification

    if not inbox.allowed(request.user):
        raise Http404
    if request.method == "POST":
        raw = request.POST.get("slot", "")
        if not raw.isascii() or not raw.isdigit() or len(raw) > 18:
            return HttpResponse("Choose a sample event option.", status=400)
        try:
            inbox.book(request.user, int(raw))
        except services.RegistrationError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Test booking created. Check the email status below.")
        return redirect("test_email")
    slots = [slot for slot in inbox.choices() if slot.event.registration_open()
             and not slot.event.questions.filter(is_active=True, required=True).exists()]
    recent = Notification.objects.filter(
        registration__inbox_test=True, kind__in=("confirmation", "cancellation")
    ).select_related("event", "registration__slot").order_by("-pk")[:10]
    return render(request, "admin/test_email.html", {
        **admin.site.each_context(request), "title": "Test a confirmation email",
        "slots": slots, "recent": recent,
    })


@user_passes_test(lambda u: u.is_active and u.is_superuser, login_url="/review/")
@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def retention_dashboard(request):
    from church.models import ContactMessage
    from events.models import Event
    from .retention import cleanup, deletion_allowed

    if request.method == "POST":
        item = request.POST.get("resolve", "")
        if not item.isdecimal() or len(item) > 18 or request.POST.get("confirmed") != "yes":
            return HttpResponse("Select the resolved message and confirm.", status=400)
        if ContactMessage.objects.filter(pk=item, resolved_at=None).update(resolved_at=timezone.now()):
            PrivacyLog.objects.create(action="resolved", actor=request.user, counts={"contacts": 1})
            messages.success(request, "Message marked resolved. Its retention period begins today.")
        return redirect("retention_dashboard")
    return render(request, "admin/retention.html", {
        **admin.site.each_context(request), "title": "Automatic deletion",
        "due": cleanup(), "staging": deletion_allowed(),
        "last_run": PrivacyLog.objects.filter(action__in=["cleanup", "checked"]).order_by("-created_at").first(),
        "activity": PrivacyLog.objects.order_by("-created_at")[:12],
        "sheets": Event.objects.filter(is_template=False).order_by("title"),
        "open_messages": ContactMessage.objects.filter(resolved_at=None),
    })


def public_photo(request, path):
    """Only serve web sizes used by pages currently public on this site."""
    site = Site.find_for_request(request)
    if site is None:
        return False
    image_model = get_image_model()
    sizes = image_model.get_rendition_model().objects.filter(
        file=path, filter_spec__in=PHOTO_SIZES
    )
    pages = Page.objects.live().public().descendant_of(site.root_page, inclusive=True)
    return ReferenceIndex.objects.filter(
        base_content_type=ContentType.objects.get_for_model(Page),
        object_id__in=pages.values_list(Cast("pk", CharField()), flat=True),
        to_content_type=ContentType.objects.get_for_model(image_model),
        to_object_id__in=sizes.values_list(Cast("image_id", CharField()), flat=True),
    ).exists()


@require_safe
def image(request, path):
    # Documents must pass through Wagtail's permission checks.
    types = {"jpg": "jpeg", "jpeg": "jpeg", "webp": "webp", "png": "png",
             "gif": "gif", "avif": "avif"}
    fmt = types.get(path.rsplit(".", 1)[-1].lower())
    if not fmt or not path.startswith(("images/", "original_images/", "avatar_images/")):
        raise Http404
    # Asked every time, so a photo stops being served the moment its page is unpublished.
    public = path.startswith("images/") and public_photo(request, path)
    if settings.STAGING and not public and not request.user.is_authenticated:
        raise Http404
    upload = Upload.objects.filter(pk=path)
    created = upload.values_list("created", flat=True).first()
    if created is None:
        raise Http404
    # A stored file never changes. If one is deleted and its name used again, the time differs.
    etag = f'"{created.timestamp():.6f}"'
    response = get_conditional_response(request, etag=etag)
    if response is None:
        response = HttpResponse(photo_bytes(upload, path, etag), content_type="image/" + fmt)
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    if public:
        # Only the visitor's own browser keeps a copy, for a day. After that it asks whether it is still current.
        response["Cache-Control"] = "private, max-age=86400"
        response["ETag"] = etag
    return response


def photo_bytes(upload, path, etag):
    """The file itself, from the server's disk when possible. Postgres sends twice the size of a photo."""
    key = path + etag
    data = caches["photos"].get(key) if path.startswith("images/") else None
    if data is None:
        data = upload.values_list("data", flat=True).first()
        if data is None:  # deleted a moment ago
            raise Http404
        data = bytes(data)
        if path.startswith("images/"):  # web sizes; originals are large and rarely opened
            caches["photos"].set(key, data)
    return data


@csrf_exempt
@require_POST
def tick(request):
    # Machine-only endpoint, no browser/session authentication or input.
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer ") or len(auth) < 40:
        raise Http404
    digest = hashlib.sha256(auth[7:].encode()).hexdigest()
    jobs = Scheduler.objects.filter(digest=digest)
    if not jobs.exists():
        raise Http404
    now = timezone.now()
    if jobs.filter(Q(last_run=None) | Q(last_run__lt=now - timedelta(minutes=5))).update(last_run=now):
        from events.notifications import run_scheduler
        run_scheduler()
    return HttpResponse(status=204)

