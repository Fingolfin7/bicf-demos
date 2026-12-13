"""Repeatable import of the Crossroads demo content into Wagtail.

Rules:
* Everything created is recorded in ImportRecord.
* A repeat import updates an object only if its source changed AND nobody
  edited it in the CMS since the last import (pages: a newer revision;
  other objects: the stored field fingerprint differs). --force overrides.
* Objects deleted in the CMS are not recreated.
* Objects that already exist but were not created by the import are left alone.
* Skipped: test-only pages, demo "taken" counts, sign-up sheets (owned by the
  events app), the demo theme previews.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import markdown
import yaml
from django.contrib.contenttypes.models import ContentType
from django.core.files.images import ImageFile
from django.db import transaction
from wagtail.images import get_image_model
from wagtail.models import Collection, Page, Site

from .blocks import FACT_DEFAULTS, MISSION_POINTS, QUARTER_DEFAULTS
from .models import (EventPage, Group, HomePage, ImportRecord, MenuSettings, SiteSettings, StandardPage,
                     ThoughtIndexPage, ThoughtPage, VisitPage, WeekPage)

SKIP_PAGES = {"test-page"}
FORM_MAP = {"contact": "contact", "prayer-request": "prayer"}
COLLECTION_NAME = "Crossroads photos"
QUARTER_IMAGES = ["ya-market", "church-family", "congregation-singing", "ya-bowling"]
QUARTER_PAGES = ["new-to-bicf", "our-story", "what-we-believe", None]  # None = week page

FAQS = [
    ("Do I need to speak Czech?", "No. We speak English in our gatherings, but we love to hear many languages being used in times of fellowship."),
    ("What should I wear?", "We are an informal group, so come in whatever clothing is comfortable."),
    ("Can I bring my children?", "Please do. There is a nursery where parents can stay with their babies, a Toddlers Sunday School for ages 1 to 4, and a children’s ministry for ages 4 to 15 on Sunday evenings."),
    ("Do I have to join in?", "We invite you to participate in as much or as little as you would like. We tend to be friendly, so you will probably get to meet a few of us."),
    ("I’m not a Christian. Can I still come?", "Yes. Don’t feel like you need to agree or be a Christian to come; we welcome any who would like to join our service. The goal isn’t conformity."),
]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def read_frontmatter(path):
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        _, front, body = text.split("---", 2)
        return yaml.safe_load(front) or {}, body.strip(), text
    return {}, text.strip(), text


def md_to_html(text):
    return markdown.markdown(text or "", output_format="html")


def stream(*items):
    """Raw StreamField JSON from (type, value) pairs."""
    return json.dumps([{"type": t, "value": v, "id": str(uuid.uuid4())} for t, v in items])


def body_stream(md):
    return stream(("paragraph", md_to_html(md))) if (md or "").strip() else "[]"


@dataclass
class Report:
    lines: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)

    def add(self, status, key, note=""):
        self.counts[status] = self.counts.get(status, 0) + 1
        self.lines.append(f"{status:<10} {key}{'  — ' + note if note else ''}")


class Importer:
    def __init__(self, content_dir, media_dir=None, force=False):
        self.content = Path(content_dir)
        self.media = Path(media_dir) if media_dir else None
        self.force = force
        self.report = Report()
        self.images = {}
        self.pages = {}
        self.records = {}

    # ------------------------------------------------------------ helpers
    def _record(self, key, obj, source_hash, revision_id=None, state_hash=""):
        ImportRecord.objects.update_or_create(key=key, defaults={
            "content_type": ContentType.objects.get_for_model(obj, for_concrete_model=True),
            "object_id": obj.pk, "source_hash": source_hash, "revision_id": revision_id, "state_hash": state_hash})

    def image_id(self, path):
        if not path:
            return None
        return self.images.get(Path(str(path)).stem)

    def page_id(self, slug):
        page = self.pages.get(slug)
        return page.pk if page else None

    def sync_page(self, key, parent, model, slug, fields, source, adopt=None):
        """Create or update one page. Returns the page (or None if deleted in the CMS)."""
        src_hash = digest(source)
        rec = self.records.get(key)
        if rec is not None:
            page = rec.get_object()
            if page is None:
                self.report.add("skipped", key, "deleted in the CMS, not recreated")
                return None
            if page.latest_revision_id != rec.revision_id and not self.force:
                self.report.add("kept", key, "edited in the CMS")
                return page
            if rec.source_hash == src_hash and not self.force:
                self.report.add("unchanged", key)
                return page
            return self._publish(key, page, fields, src_hash, "updated")
        if adopt is not None:
            return self._publish(key, adopt, fields, src_hash, "created")
        existing = parent.get_children().filter(slug=slug).first()
        if existing is not None:
            self.report.add("kept", key, "a page with this address already exists and was not made by the import")
            return existing.specific
        page = model(slug=slug, **{k: v for k, v in fields.items()})
        parent.add_child(instance=page)
        return self._publish(key, page, {}, src_hash, "created")

    def _publish(self, key, page, fields, src_hash, status):
        for name, value in fields.items():
            setattr(page, name, value)
        revision = page.save_revision()
        revision.publish()
        latest = Page.objects.filter(pk=page.pk).values_list("latest_revision_id", flat=True).first()
        self._record(key, page, src_hash, revision_id=latest or revision.pk)
        self.report.add(status, key)
        return page

    def sync_object(self, key, obj, apply, state, source, existing_unmanaged=False):
        """Create/update a non-page object (settings, groups). `apply(obj)` sets fields and saves."""
        src_hash = digest(source)
        rec = self.records.get(key)
        if rec is not None:
            current = rec.get_object()
            if current is None:
                self.report.add("skipped", key, "deleted in the CMS, not recreated")
                return None
            if state(current) != rec.state_hash and not self.force:
                self.report.add("kept", key, "edited in the CMS")
                return current
            if rec.source_hash == src_hash and not self.force:
                self.report.add("unchanged", key)
                return current
            obj, status = current, "updated"
        elif existing_unmanaged:
            self.report.add("kept", key, "already exists and was not made by the import")
            return obj
        else:
            status = "created"
        apply(obj)
        obj.refresh_from_db()
        self._record(key, obj, src_hash, state_hash=state(obj))
        self.report.add(status, key)
        return obj

    # ------------------------------------------------------------ steps
    def run(self):
        with transaction.atomic():
            self.records = {r.key: r for r in ImportRecord.objects.select_related("content_type")}
            self.import_media()
            site, home, home_created = self.ensure_home()
            self.import_pages(home)
            visit = self.import_visit(home)
            week = self.import_week(home)
            thoughts = self.import_thought_index(home)
            if week is not None:
                self.import_events(week)
            if thoughts is not None:
                self.import_thoughts(thoughts)
            self.import_groups(week)
            self.import_settings(site)
            self.import_menus(site)
            self.import_home_body(home, home_created, week, visit)
        return self.report

    def import_media(self):
        Image = get_image_model()
        if self.media is None or not self.media.is_dir():
            # Still reuse images imported earlier.
            for key, rec in self.records.items():
                if key.startswith("media:") and (img := rec.get_object()):
                    self.images[key[6:]] = img.pk
            return
        root = Collection.get_first_root_node()
        collection = Collection.objects.filter(name=COLLECTION_NAME).first() or root.add_child(name=COLLECTION_NAME)
        for path in sorted(self.media.glob("*.webp")):
            stem = path.stem
            if stem.endswith("-sm"):
                continue  # small copies: Wagtail makes its own renditions
            key = f"media:{stem}"
            rec = self.records.get(key)
            if rec is not None:
                img = rec.get_object()
                if img is None:
                    self.report.add("skipped", key, "deleted in the CMS, not recreated")
                else:
                    self.images[stem] = img.pk
                    self.report.add("unchanged", key)
                continue
            img = Image.objects.filter(title=stem, collection=collection).first()
            status = "adopted"
            if img is None:
                with path.open("rb") as fh:
                    img = Image(title=stem, collection=collection, file=ImageFile(fh, name=path.name))
                    if hasattr(img, "_set_image_file_metadata"):
                        img._set_image_file_metadata()
                    img.save()
                status = "created"
            self._record(key, img, digest(path.name))
            self.images[stem] = img.pk
            self.report.add(status, key)

    def ensure_home(self):
        site = Site.objects.filter(is_default_site=True).select_related("root_page").first()
        if site is not None and isinstance(site.root_page.specific, HomePage):
            home = site.root_page.specific
            self.pages[""] = home
            return site, home, False
        home = HomePage.objects.first()
        created = False
        if home is None:
            root = Page.get_first_root_node()
            slug = "home" if not root.get_children().filter(slug="home").exists() else "bicf-home"
            home = HomePage(title="Home", slug=slug)
            root.add_child(instance=home)
            created = True
        if site is None:
            site = Site.objects.create(hostname="localhost", port=80, root_page=home, is_default_site=True,
                                       site_name="BICF")
        else:
            old_root = site.root_page
            site.root_page = home
            site.save()
            self._remove_welcome_page(old_root)
        self.report.add("created" if created else "kept", "home:site", "set as the site's home page")
        self.pages[""] = home
        return site, home, created

    @staticmethod
    def _remove_welcome_page(page):
        """Delete Wagtail's untouched default 'Welcome' page, nothing else."""
        if (page.content_type.model_class() is Page and page.depth == 2 and not page.get_children().exists()
                and page.title.startswith("Welcome to your new Wagtail site")
                and not Site.objects.filter(root_page=page).exists()):
            page.delete()

    def import_pages(self, home):
        folder = self.content / "pages"
        for path in sorted(folder.glob("*.md")):
            slug = path.stem
            if slug in SKIP_PAGES:
                self.report.add("ignored", f"page:{slug}", "test-only content")
                continue
            front, body, raw = read_frontmatter(path)
            fields = {
                "title": front.get("title") or slug,
                "summary": front.get("summary") or "",
                "image_id": self.image_id(front.get("image")),
                "body": body_stream(body),
                "form": FORM_MAP.get(front.get("form") or "", ""),
            }
            page = self.sync_page(f"page:{slug}", home, StandardPage, slug, fields, [raw, fields["image_id"]])
            if page is not None:
                self.pages[slug] = page

    def import_visit(self, home):
        contact = self.pages.get("contact")
        fields = {
            "title": "Your first Sunday", "seo_title": "Plan a visit", "lead": "",
            "image_id": self.image_id("hall-wide"), "meet_image_id": self.image_id("worship-joy"),
            "meet_page_id": contact.pk if contact else None,
            "faqs": stream(*[("faq", {"question": q, "answer": a}) for q, a in FAQS]),
        }
        source = ["visit-v1", fields["image_id"], fields["meet_image_id"], fields["meet_page_id"], FAQS]
        page = self.sync_page("visit", home, VisitPage, "visit", fields, source)
        if page is not None:
            self.pages["visit"] = page
        return page or VisitPage.objects.first()

    def import_week(self, home):
        fields = {"title": "This week"}
        page = self.sync_page("week", home, WeekPage, "week", fields, ["week-v1"])
        if page is not None:
            self.pages["week"] = page
        return page if isinstance(page, WeekPage) else WeekPage.objects.first()

    def import_thought_index(self, home):
        fields = {"title": "Going deeper"}
        page = self.sync_page("thoughts", home, ThoughtIndexPage, "thoughts", fields, ["thoughts-v1"])
        if page is not None:
            self.pages["thoughts"] = page
        return page if isinstance(page, ThoughtIndexPage) else ThoughtIndexPage.objects.first()

    def import_events(self, week):
        for path in sorted((self.content / "events").glob("*.md")):
            slug = path.stem
            front, body, raw = read_frontmatter(path)
            fields = {
                "title": front["title"], "date": front["date"], "time": str(front.get("time") or ""),
                "location": front.get("location") or "", "summary": front.get("summary") or "",
                "image_id": self.image_id(front.get("image")), "body": body_stream(body),
                "signup_slug": front.get("signup") or "",
                "is_sample": True,  # the demo events are examples, not real plans
            }
            self.sync_page(f"event:{slug}", week, EventPage, slug, fields, [raw, fields["image_id"]])

    def import_thoughts(self, index):
        for path in sorted((self.content / "thoughts").glob("*.md")):
            slug = path.stem
            front, body, raw = read_frontmatter(path)
            fields = {
                "title": front["title"], "date": front["date"], "author": front.get("author") or "BICF",
                "excerpt": front.get("excerpt") or "", "image_id": self.image_id(front.get("image")),
                "scripture": front.get("scripture") or "", "body": body_stream(body),
            }
            self.sync_page(f"thought:{slug}", index, ThoughtPage, slug, fields, [raw, fields["image_id"]])

    @staticmethod
    def _group_state(g):
        return digest([g.name, g.day, g.time, g.frequency, g.place, g.audience, g.contact, g.description,
                       g.image_id, g.page_id, g.sort_order])

    def import_groups(self, week):
        for path in sorted((self.content / "groups").glob("*.yml")):
            slug = path.stem
            raw = path.read_text(encoding="utf-8")
            data = yaml.safe_load(raw) or {}
            page = self.pages.get(data.get("page") or "")
            values = {
                "name": data["name"], "day": data["day"], "time": str(data.get("time") or ""),
                "frequency": data.get("frequency") or "Every week", "place": data.get("place") or "",
                "audience": data.get("audience") or "", "contact": data.get("contact") or "",
                "description": data.get("description") or "", "image_id": self.image_id(data.get("image")),
                "page_id": page.pk if page else None, "sort_order": int(data.get("order", 50)),
            }
            existing = Group.objects.filter(slug=slug).first()

            def apply(obj, values=values):
                for k, v in values.items():
                    setattr(obj, k, v)
                obj.save()

            obj = existing or Group(slug=slug)
            unmanaged = existing is not None and f"group:{slug}" not in self.records
            self.sync_object(f"group:{slug}", obj, apply, self._group_state, [raw, values["image_id"], values["page_id"]],
                             existing_unmanaged=unmanaged)

    @staticmethod
    def _settings_state(s):
        return digest([s.name, s.short_name, s.tagline, s.intro, s.mission, s.service_day, s.service_time, s.venue,
                       s.address, s.area, s.map_url, s.email, s.facebook, list(s.directions.get_prep_value())])

    def import_settings(self, site):
        path = self.content / "settings.json"
        if not path.exists():
            return
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        obj = SiteSettings.for_site(site)

        def apply(s):
            s.name, s.short_name, s.tagline = data["name"], data["shortName"], data["tagline"]
            s.intro, s.mission = data["intro"], data["mission"]
            s.service_day, s.service_time = data["serviceDay"], data["serviceTime"]
            s.venue, s.address, s.area, s.map_url = data["venue"], data["address"], data["area"], data["mapUrl"]
            s.email, s.facebook = data["email"], data.get("facebook", "")
            s.directions = stream(*[("direction", {"step": d["step"], "detail": d["detail"]}) for d in data.get("directions", [])])
            s.save()

        self.sync_object("settings", obj, apply, self._settings_state, raw)

    @staticmethod
    def _menu_state(m):
        return digest([list(m.join_in.get_prep_value()), list(m.who_we_are.get_prep_value()), list(m.more.get_prep_value())])

    def import_menus(self, site):
        path = self.content / "menus.json"
        if not path.exists():
            return
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        obj = MenuSettings.for_site(site)

        def ids(slugs):
            out = []
            for slug in slugs:
                if slug in SKIP_PAGES or slug not in self.pages:
                    continue
                out.append(("page", self.pages[slug].pk))
            return stream(*out)

        def apply(m):
            m.join_in = ids(data.get("joinIn", []))
            m.who_we_are = ids(data.get("whoWeAre", []))
            m.more = ids(data.get("more", []))
            m.save()

        self.sync_object("menus", obj, apply, self._menu_state, [raw, sorted((k, p.pk) for k, p in self.pages.items())])

    def import_home_body(self, home, home_created, week, visit):
        def link(label, slug=None, url=""):
            return {"label": label, "page": self.page_id(slug) if slug is not None else None, "url": url}

        quarters = []
        for q, img, slug in zip(QUARTER_DEFAULTS, QUARTER_IMAGES, QUARTER_PAGES):
            target = self.pages.get(slug) if slug else week
            quarters.append({**q, "image": self.image_id(img), "page": target.pk if target else None})
        visit_id = visit.pk if visit else None
        week_id = week.pk if week else None
        body = stream(
            ("hero", {"title": "Paths that cross", "highlight": "in Brno.", "intro": "",
                      "primary": {"label": "Plan your first Sunday", "page": visit_id, "url": "/visit/"},
                      "secondary": {"label": "What’s on", "page": week_id, "url": "/week/"},
                      "quarters": quarters}),
            ("facts", {"heading": "Your first Sunday, in four parts", "facts": FACT_DEFAULTS,
                       "link": {"label": "Directions and a map", "page": visit_id, "url": "/visit/"}}),
            ("mission", {"label": "Why we’re here", "text": "", "points": MISSION_POINTS,
                         "link": link("What we believe", "what-we-believe", "/what-we-believe/")}),
            ("weekly_groups", {"heading": "During the week", "include_sunday": False,
                               "link": {"label": "Full schedule", "page": week_id, "url": "/week/"}}),
            ("upcoming_events", {"heading": "Coming up", "count": 3,
                                 "link": {"label": "All events", "page": week_id, "url": "/week/"}}),
            ("latest_thought", {"label": "From Going deeper",
                                "link": link("More reflections", "thoughts", "/thoughts/")}),
            ("prayer", {"title": "Where can we pray for you?",
                        "text": "Fill in the prayer box and our team will be praying for you. Your name and email are optional.",
                        "link": link("Open the prayer box", "prayer-box", "/prayer-box/")}),
        )
        source = ["home-v1", quarters, visit_id, week_id, sorted((k, p.pk) for k, p in self.pages.items())]
        fields = {"title": "Home", "body": body}
        if "home" in self.records:
            self.sync_page("home", None, HomePage, home.slug, fields, source)
        elif home_created or not list(home.body):
            self.sync_page("home", None, HomePage, home.slug, fields, source, adopt=home)
        else:
            self.report.add("kept", "home", "the home page already had sections before the import")
