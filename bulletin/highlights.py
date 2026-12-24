"""Resolve cards against the same public content visible in the member app."""
from django.urls import reverse

from church.models import NewsletterPage, ThoughtPage
from church.queries import latest_thought


def _post(post):
    return {"title": post.title, "label": post.kind, "date": post.date, "image": post.image,
            "href": reverse("bulletin:story", args=[post.pk]), "action": "Read now"}


def _event(item):
    sheet = item.get("sheet")
    page = item.get("page")
    return {"title": item["title"], "date": item["date"], "label": "Sample event" if item["sample"] else "Event",
            "image": page.image if page else None, "event": True,
            "href": sheet.get_absolute_url() + "?app=1" if sheet else page.url,
            "action": "Sign up" if sheet and sheet.registration_open() else "Event details"}


def _automatic(home, events):
    for section in home.body:
        if section.block_type == "hero":
            photo = next((q for q in section.value["quarters"] if q["image"]), None)
            if photo:
                yield {"title": photo["word"], "href": photo.href, "image": photo["image"],
                       "alt": photo["alt"], "label": "Life at BICF"}
            break
    going_ahead = next((item for item in events if not item.get("canceled")), None)
    if going_ahead:
        yield _event(going_ahead)
    issue = NewsletterPage.objects.live().public().order_by("-date", "-pk").select_related("image").first()
    article = latest_thought()
    for post in (issue, article):
        if post:
            yield _post(post)


def _manual(home, events, forms):
    events = [item for item in events if not item.get("canceled")]
    pages = {item["page"].pk: _event(item) for item in events if item.get("page")}
    sheets = {item["sheet"].slug: _event(item) for item in events if item.get("sheet")}
    for sheet in forms:
        sheets[sheet.slug] = {"title": sheet.title, "label": "Sample signup" if sheet.is_sample else "Signup",
                              "href": sheet.get_absolute_url() + "?app=1", "action": "Sign up"}
    ids = [block.value["page"].pk for block in home.highlights
           if block.block_type == "page" and block.value.get("page")]
    for model in (NewsletterPage, ThoughtPage):
        for post in model.objects.live().public().filter(pk__in=ids).select_related("image"):
            pages[post.pk] = _post(post)
    for block in home.highlights:
        value = block.value
        if block.block_type == "photo":
            if value.get("image"):
                yield {"label": "Life at BICF", "title": value["title"], "image": value["image"],
                       "alt": value["alt"], "href": value["url"]}
            continue
        if block.block_type == "page":
            card = pages.get(getattr(value.get("page"), "pk", None))
        else:
            card = sheets.get(value["signup"])
        if card:
            cover = value.get("cover")
            if cover and cover.get("image"):
                card = {**card, "image": cover["image"], "alt": cover["alt"]}
            yield card


def cards(home, events, forms):
    if not home or home.highlight_mode == "hidden":
        return []
    if home.highlight_mode == "manual":
        return list(_manual(home, events, forms))
    return list(_automatic(home, events))
