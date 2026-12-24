import calendar as dates
import json
from datetime import date, timedelta

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.core.paginator import Paginator
from django.db import models
from django.urls import reverse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe, require_http_methods
from django.views.decorators.csrf import ensure_csrf_cookie

from bicf.gate import too_many
from church import queries
from church.models import HomePage, NewsletterPage, SiteSettings, ThoughtPage, settings_for
from wagtail.models import Page
from events.models import Event
from events import conf

from . import highlights, mail, push
from .models import Announcement, Device, EmailPreference, GroupSignup, Sunday


def public_sheets():
    return Event.objects.filter(is_published=True, is_template=False, status=Event.Status.SCHEDULED)


def schedule():
    sheets = {sheet.slug: sheet for sheet in public_sheets().filter(starts_at__gte=timezone.now())}
    items = []
    for page in queries.upcoming_events():
        sheets.pop(page.signup_slug, None)
        # A canceled event stays listed, marked as canceled, so nobody travels to it.
        sheet = page.sheet if page.sheet and page.sheet.is_published else None
        items.append(dict(date=page.date, title=page.title, time=page.time, place=page.location,
                          summary=page.summary, sample=page.is_sample or (sheet and sheet.is_sample),
                          page=page, sheet=None if page.canceled else sheet, canceled=page.canceled))
    forms = []
    for sheet in sheets.values():
        if sheet.standalone:
            if sheet.registration_open():
                forms.append(sheet)
            continue
        start = sheet.local_starts_at
        items.append(dict(date=start.date(), title=sheet.title,
                          time=sheet.time_label,
                          place=sheet.location, summary=sheet.summary or sheet.intro, sample=sheet.is_sample,
                          sheet=sheet))
    return sorted(items, key=lambda item: (item["date"], item["time"])), forms


def services(request, start, end):
    church = settings_for(SiteSettings, request)
    day = start + timedelta(days=6 - start.weekday())
    details = {row.date: row for row in Sunday.objects.filter(date__range=(day, end))}
    while day <= end:
        sunday = details.get(day)
        yield dict(date=day, title=sunday.topic if sunday else "Sunday service", service=True,
                   time=church.service_time, place=church.venue, summary=sunday.notes if sunday else "",
                   speaker=sunday.speaker if sunday else "", sample=sunday and sunday.sample,
                   map_url=church.map_url, address=church.address)
        day += timedelta(days=7)


def publications():
    return Page.objects.type(ThoughtPage, NewsletterPage).live().public()


def notices():
    return Announcement.objects.select_related("event", "event_page", "reading").filter(
        models.Q(reading=None) | models.Q(reading__in=publications()))


@require_safe
def reading(request):
    category = request.GET.get("type")
    models_to_show = {"articles": [ThoughtPage], "newsletters": [NewsletterPage]}
    posts = []
    for model in models_to_show.get(category, [ThoughtPage, NewsletterPage]):
        posts.extend(model.objects.live().public().select_related("image").defer("body"))
    posts.sort(key=lambda post: (post.date, post.pk), reverse=True)
    return render(request, "bulletin/reading.html", {
        "posts": Paginator(posts, 12).get_page(request.GET.get("page")),
        "category": category if category in models_to_show else "",
    })


@require_safe
def story(request, pk):
    post = get_object_or_404(publications(), pk=pk).specific
    return render(request, "bulletin/story.html", {"page": post})


@require_safe
def home(request):
    return render_home(request, HomePage.objects.live().public().first())


def render_home(request, page):
    today = queries.prague_today()
    events, forms = schedule()
    sunday = next(services(request, today, today + timedelta(days=6)))
    return TemplateResponse(request, "bulletin/home.html", {
        "sunday": sunday, "events": events[:4], "forms": forms, "notice": notices().first(),
        "cards": highlights.cards(page, events, forms),
        "edit_home": page if page and request.user.is_authenticated and page.permissions_for_user(request.user).can_edit() else None,
        "today": today,
    })


@require_safe
def calendar(request):
    today = queries.prague_today()
    try:
        month = date.fromisoformat(request.GET.get("month", "") + "-01")
        if not 1900 <= month.year <= 2100:
            raise ValueError
    except ValueError:
        month = today.replace(day=1)
    following = (month + timedelta(days=32)).replace(day=1)
    end = following - timedelta(days=1)
    events, _ = schedule()
    items = [item for item in events if month <= item["date"] <= end]
    items.extend(services(request, max(today, month), end))
    items.sort(key=lambda item: (item["date"], item["time"]))
    return render(request, "bulletin/calendar.html", {
        "today": today, "month": month, "previous": month - timedelta(days=1), "following": following,
        "weeks": dates.Calendar().monthdatescalendar(month.year, month.month),
        "active": {item["date"] for item in items}, "events": items,
    })


@require_safe
def groups(request):
    links = {link.group_id: link.sheet for link in GroupSignup.objects.select_related("sheet")
             .filter(sheet__in=public_sheets()) if link.sheet.registration_open()}
    groups = queries.sorted_groups()
    return render(request, "bulletin/groups.html", {
        "groups": [(g, links.get(g.pk)) for g in groups if g.slug != "sunday"],
        "forms": [s for s in public_sheets().filter(standalone=True).exclude(pk__in=[s.pk for s in links.values()])
                  if s.registration_open()],
    })


@ensure_csrf_cookie
@require_safe
def updates(request):
    return render(request, "bulletin/updates.html", {
        "notices": notices()[:50], "public_key": push.public_key(),
    })


@require_safe
def latest(request):
    """Open app pages ask this every 45 seconds, so the answer is remembered and the database can sleep."""
    version = cache.get("latest:version", 0)
    found = cache.get(f"latest:{version}")
    if found is None:
        found = notices().values_list("pk", flat=True).first() or 0
        cache.set(f"latest:{version}", found, 60 * 60)
    return JsonResponse({"id": found})


def own_preference(request):
    """The confirmed subscription this browser may change without another email."""
    token = request.session.get("email_updates")
    return EmailPreference.objects.filter(token=token).first() if token else None


@require_http_methods(["GET", "HEAD", "POST"])
def details(request):
    preference, form, problem = own_preference(request), None, ""
    if request.method == "POST":
        if too_many("bulletin:preferences", 60):
            return HttpResponse(status=429)
        choices = {name: request.POST.get(name) == "on" for name in mail.CATEGORIES}
        email = request.POST.get("email", "").strip().lower()
        if preference and email in ("", preference.email):
            if any(choices.values()):
                mail.subscribe(preference.email, choices)
                request.session["email_saved"] = "Saved. Your email updates have changed."
            else:
                preference.delete()
                request.session.pop("email_updates", None)
                request.session["email_saved"] = "You won’t get any more updates by email."
            return redirect(reverse("bulletin:details") + "#email")
        try:
            validate_email(email)
        except ValidationError:
            problem = "Enter an email address like name@example.com."
        else:
            problem = ("" if any(choices.values()) else "Tick at least one kind of update.") \
                or mail.ask_to_confirm(email, choices)
        if not problem:
            request.session["email_saved"] = "Almost done. Open the link we just emailed you to start your updates."
            return redirect(reverse("bulletin:details") + "#email")
        form = {"email": email, **choices}
    if form is None:
        form = {name: getattr(preference, name, False) for name in ("email", *mail.CATEGORIES)}
        form["email"] = form["email"] or getattr(request.user, "email", "")
    return render(request, "bulletin/details.html", {
        "live_email": conf.live_email(), "preference": preference, "form": form, "problem": problem,
        "saved": request.session.pop("email_saved", ""),
    })


@require_http_methods(["GET", "HEAD", "POST"])
def confirm(request, token):
    found = mail.read_link(token)
    if found and request.method == "POST":
        request.session["email_updates"] = str(mail.subscribe(*found).token)
        request.session["email_saved"] = "You’re all set. Your email updates are on."
        return redirect(reverse("bulletin:details") + "#email")
    email, choices = found or ("", None)
    return render(request, "bulletin/confirm.html", {"email": email, "choices": choices})


@require_http_methods(["GET", "HEAD", "POST"])
def unsubscribe(request, token):
    if request.method == "POST":
        if request.POST.get("action") == "change" and EmailPreference.objects.filter(token=token).exists():
            request.session["email_updates"] = str(token)
            return redirect(reverse("bulletin:details") + "#email")
        EmailPreference.objects.filter(token=token).delete()
    return render(request, "bulletin/unsubscribe.html", {"done": request.method == "POST"})


@require_POST
def device(request):
    if too_many("bulletin:devices", 120):
        return HttpResponse(status=429)
    if request.content_type != "application/json" or len(request.body) > 4096:
        return HttpResponse(status=400)
    try:
        data = json.loads(request.body)
        endpoint, keys = push.validate_subscription(data)
        action = data["action"]
    except (ValueError, KeyError, TypeError):
        return HttpResponse(status=400)
    if action == "subscribe":
        Device.objects.update_or_create(endpoint=endpoint, defaults={"keys": keys})
    elif action == "unsubscribe":
        Device.objects.filter(endpoint=endpoint, keys=keys).delete()
    elif action == "status":
        return JsonResponse({"active": Device.objects.filter(endpoint=endpoint, keys=keys).exists()})
    else:
        return HttpResponse(status=400)
    return HttpResponse(status=204)
