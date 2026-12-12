import hashlib
from datetime import timedelta

from django.http import Http404, HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe
from django.db.models import Q

from .models import Scheduler, Upload


@require_safe
def image(request, path):
    # Documents must pass through Wagtail's permission checks.
    types = {"jpg": "jpeg", "jpeg": "jpeg", "webp": "webp", "png": "png",
             "gif": "gif", "avif": "avif"}
    fmt = types.get(path.rsplit(".", 1)[-1].lower())
    if not fmt or not path.startswith(("images/", "original_images/", "avatar_images/")):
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
    return HttpResponse(status=204)

