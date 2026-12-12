"""iCalendar and add-to-calendar helpers. Times are entered in Prague time and
emitted in UTC so every calendar app shows the correct local time."""

from datetime import timedelta, timezone as dt_timezone
from urllib.parse import urlencode, urlsplit

from django.utils import timezone

from . import conf


def _escape(text):
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line):
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts, current = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        limit = 75 if not parts else 74
        if len(current) + len(b) > limit:
            parts.append(current.decode("utf-8"))
            current = b""
        current += b
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _utc(dt):
    return dt.astimezone(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _date_range(event):
    """(start, end) strings and whether they are DATE values."""
    tz = conf.local_tz()
    if event.all_day:
        start = event.starts_at.astimezone(tz).date()
        end_src = event.ends_at.astimezone(tz).date() if event.ends_at else start
        end = end_src + timedelta(days=1)
        return start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), True
    return _utc(event.starts_at), _utc(event.effective_ends_at), False


def event_url(event):
    return conf.site_url() + event.get_absolute_url()


def build_ics(event):
    start, end, is_date = _date_range(event)
    host = urlsplit(conf.site_url()).hostname or "bicf"
    description = event.summary or event.intro or ""
    if event.time_note:
        description = f"{event.time_note}\n\n{description}".strip()
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//BICF//Events//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:event-{event.pk}@{host}",
        f"SEQUENCE:{event.change_version}",
        f"DTSTAMP:{_utc(timezone.now())}",
    ]
    if is_date:
        lines += [f"DTSTART;VALUE=DATE:{start}", f"DTEND;VALUE=DATE:{end}"]
    else:
        lines += [f"DTSTART:{start}", f"DTEND:{end}"]
    lines += [
        f"SUMMARY:{_escape(event.title)}",
        f"DESCRIPTION:{_escape(description)}",
        f"URL:{event_url(event)}",
        f"STATUS:{'CANCELLED' if event.is_canceled else 'CONFIRMED'}",
    ]
    if event.location:
        lines.append(f"LOCATION:{_escape(event.location)}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def google_calendar_url(event):
    start, end, _ = _date_range(event)
    params = {
        "action": "TEMPLATE",
        "text": event.title,
        "dates": f"{start}/{end}",
        "details": f"{event.summary}\n\n{event_url(event)}".strip(),
        "location": event.location,
        "ctz": str(conf.local_tz()),
    }
    return "https://calendar.google.com/calendar/render?" + urlencode(params)
