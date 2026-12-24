import logging
import re

from django import template
from django.utils.html import format_html, mark_safe
from django.utils.html import escape

from church import queries

register = template.Library()
logger = logging.getLogger(__name__)

# The sizes visitors get. The smallest is for thumbnails and small cards, sharp on any phone.
PHOTO_SIZES = ["width-480|format-webp", "width-720|format-webp", "width-1200|format-webp"]
FIRST_TIME_RE = re.compile(r"\d{1,2}:\d{2}")


@register.filter
def friendly_time(value):
    """'17:00' -> '5 pm', '09:30' -> '9:30 am'. Anything else is returned unchanged."""
    return queries.friendly_time(value)


@register.filter
def first_time(value):
    """The first HH:MM in a free-text time, for the date cross ('' if none)."""
    m = FIRST_TIME_RE.search(str(value or ""))
    return m.group(0) if m else ""


@register.filter
def nbsp(value):
    """Keep short phrases like 'in Brno.' on one line."""
    return mark_safe(escape(value or "").replace(" ", "&nbsp;"))


@register.filter
def prague(value):
    """An aware datetime in Brno time."""
    if not value or not hasattr(value, "astimezone"):
        return value
    return value.astimezone(queries.PRAGUE)


@register.filter
def group_url(group, fallback):
    """The group's page, or the fallback link when it has none."""
    return group.url_or(fallback)


@register.filter
def signup_url(slug):
    return queries.signup_url(slug)


@register.simple_tag(takes_context=True)
def absolute(context, url):
    if not url or str(url).startswith(("http://", "https://")):
        return url or ""
    request = context.get("request")
    return request.build_absolute_uri(url) if request else url


@register.simple_tag
def picture(image, sizes="100vw", alt="", loading="", fetchpriority="", style=""):
    """A responsive <img> from a Wagtail image: 480w, 720w and 1200w WebP renditions."""
    if not image:
        return ""
    try:
        found = image.get_renditions(*PHOTO_SIZES)
        *smaller, big = (found[size] for size in PHOTO_SIZES)
    except Exception:  # missing source file etc. — leave the coloured box empty rather than fail the page
        logger.warning("Could not render image %s", getattr(image, "pk", None), exc_info=True)
        return ""
    html = format_html('<img src="{}" width="{}" height="{}" alt="{}"', big.url, big.width, big.height, alt or "")
    steps = {photo.width: photo.url for photo in (*smaller, big)}  # a small original has fewer sizes
    if len(steps) > 1:
        srcset = ", ".join(f"{url} {width}w" for width, url in steps.items())
        html += format_html(' srcset="{}" sizes="{}"', srcset, sizes)
    if loading:
        html += format_html(' loading="{}"', loading)
    if fetchpriority:
        html += format_html(' fetchpriority="{}"', fetchpriority)
    if style:
        html += format_html(' style="{}"', style)
    return html + mark_safe(">")


@register.simple_tag
def rendition_url(image, spec="width-1200|format-webp"):
    if not image:
        return ""
    try:
        return image.get_rendition(spec).url
    except Exception:
        return ""
