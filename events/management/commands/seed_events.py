"""Import signups (src/content/signups/*.yml) and their linked events (src/content/events/*.md).

Repeatable: existing events are left untouched so volunteer edits survive.
Demo "taken" counts are ignored; no registrations are created.
"""

import re
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

import yaml
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from events.conf import local_tz
from events.models import Event, Slot

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
TIME_RE = re.compile(r"(?:\b(" + "|".join(WEEKDAYS) + r")\s+)?\b(\d{1,2}):(\d{2})\b", re.I)
SLOT_NAMESPACE = uuid.UUID("6f1c7a52-4f0e-4b8e-9a51-3c1f3f0b8a01")


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())


def parse_frontmatter(text):
    if not text.startswith("---"):
        return {}, text
    _, front, body = text.split("---", 2)
    return yaml.safe_load(front) or {}, body.strip()


def parse_when(day, time_text):
    """Return (starts_at, ends_at, all_day) as aware datetimes in local time."""
    tz = local_tz()
    matches = TIME_RE.findall(str(time_text or ""))
    if not matches:
        return datetime.combine(day, time(0, 0), tz), None, True
    _, h, m = matches[0]
    start = datetime.combine(day, time(int(h), int(m)), tz)
    end = None
    if len(matches) > 1:
        weekday, h2, m2 = matches[1]
        offset = (WEEKDAYS.index(weekday.lower()) - day.weekday()) % 7 if weekday else 0
        end = datetime.combine(day + timedelta(days=offset), time(int(h2), int(m2)), tz)
        if end <= start:
            end = None
    return start, end, False


def slot_key(slug, index, label):
    return uuid.uuid5(SLOT_NAMESPACE, f"{slug}:{index}:{label}")


class Command(BaseCommand):
    help = "Import signups and linked events from src/content without overwriting existing events."

    def add_arguments(self, parser):
        parser.add_argument("--source", default=str(Path(settings.BASE_DIR) / "src" / "content"))
        parser.add_argument("--real", action="store_true",
                            help="Mark imported events as real instead of sample events.")

    def handle(self, *args, source, real=False, **options):
        root = Path(source)
        signup_dir, events_dir = root / "signups", root / "events"
        if not signup_dir.is_dir():
            raise CommandError(f"No signups directory at {signup_dir}")

        linked = {}
        if events_dir.is_dir():
            for path in sorted(events_dir.glob("*.md")):
                front, body = parse_frontmatter(path.read_text(encoding="utf-8"))
                if front.get("signup"):
                    linked[str(front["signup"])] = (front, body)

        created = skipped = 0
        for path in sorted(signup_dir.glob("*.y*ml")):
            slug = path.stem
            if Event.objects.filter(slug=slug).exists():
                skipped += 1
                self.stdout.write(f"skip {slug} (already exists)")
                continue
            signup = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            front, body = linked.get(slug, ({}, ""))
            day = _as_date(front.get("date") or signup["date"])
            starts_at, ends_at, all_day = parse_when(day, front.get("time"))
            time_text = str(front.get("time") or "")
            closes = signup.get("closes")
            closes_at = datetime.combine(_as_date(closes), time(23, 59), local_tz()) if closes else None

            with transaction.atomic():
                event = Event.objects.create(
                    slug=slug,
                    title=front.get("title") or signup.get("title") or slug,
                    summary=front.get("summary", ""),
                    intro=signup.get("intro", ""),
                    description=body,
                    location=front.get("location", ""),
                    starts_at=starts_at,
                    ends_at=ends_at,
                    all_day=all_day,
                    time_note=time_text if all_day else "",
                    registration_closes_at=closes_at,
                    image=front.get("image") or signup.get("image", ""),
                    is_sample=not real,
                )
                for index, item in enumerate(signup.get("slots") or []):
                    Slot.objects.create(
                        event=event,
                        key=slot_key(slug, index, item["label"]),
                        label=item["label"],
                        note=item.get("note", "") or "",
                        capacity=int(item.get("capacity", 0)),
                        position=index,
                    )  # "taken" is demo data and deliberately ignored
            created += 1
            self.stdout.write(f"created {slug}")
        self.stdout.write(self.style.SUCCESS(f"Imported {created}, skipped {skipped}"))
