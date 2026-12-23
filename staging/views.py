import hashlib
from datetime import timedelta

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth.decorators import user_passes_test
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from wagtail.images import get_image_model
from wagtail.models import Page, ReferenceIndex, Site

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
        file=path, filter_spec__in=["width-720|format-webp", "width-1200|format-webp"]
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
    if settings.STAGING and not request.user.is_authenticated and not public_photo(request, path):
        raise Http404
    try:
        upload = Upload.objects.get(pk=path)
    except Upload.DoesNotExist as exc:
        raise Http404 from exc
    response = HttpResponse(bytes(upload.data), content_type="image/" + fmt)
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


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
        from bulletin.mail import expire_previews
        expire_previews()
    return HttpResponse(status=204)

