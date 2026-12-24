import json
import uuid
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.db import models
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils.cache import add_never_cache_headers
from django.utils.functional import cached_property
from wagtail.admin.forms import WagtailAdminPageForm
from wagtail.admin.panels import FieldPanel, HelpPanel, MultiFieldPanel, ObjectList, TabbedInterface
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting
from wagtail.fields import StreamField
from wagtail.images import get_image_model_string
from wagtail import blocks as wagtail_blocks
from wagtail.models import Page, Site
from wagtail.search import index

from . import queries
from .blocks import AppHighlights, ContentStreamBlock, DirectionBlock, FAQBlock, HomeStreamBlock, ReadingStreamBlock
from .forms import FORMS

IMAGE_MODEL = get_image_model_string()
DAYS = [(d, d) for d in queries.DAY_ORDER]
FORM_SENT_SALT = "church.form-sent"
FORM_SENT_MAX_AGE = 15 * 60


def settings_for(model, request=None):
    """A site setting for this request, falling back to the default site, then to unsaved defaults."""
    site = Site.find_for_request(request) if request is not None else None
    if site is None:
        site = Site.objects.filter(is_default_site=True).first()
    if site is None:
        return model()
    return model.for_site(site)


def date_panel(name):
    """The browser's own date box. Wagtail's turns a date typed any other way into today."""
    return FieldPanel(name, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))


def image_field(help_text=""):
    return models.ForeignKey(IMAGE_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", help_text=help_text)


# ---------------------------------------------------------------- settings

DEFAULT_DIRECTIONS = [
    ("direction", {"step": "Get to the Haškova stop",
                   "detail": "The stop to look up is Haškova, in Lesná. IDOS will show you the best connection from where you are."}),
    ("direction", {"step": "Find the path beside BILLA",
                   "detail": "Start on the supermarket side of Okružní. Take the footpath away from the bus stops, keeping BILLA on your right."}),
    ("direction", {"step": "Stay on the footpath",
                   "detail": "Continue straight past Majdalenky to Dusíkova. The walk from the stop is about 400 metres."}),
    ("direction", {"step": "Maják is on your left",
                   "detail": "At Dusíkova, follow the short lane down to the yellow building at number 5. Turn left into the courtyard."}),
]


def default_directions():
    """Raw StreamField JSON for the default directions (a callable keeps migrations small)."""
    return json.dumps([{"type": t, "value": v, "id": str(uuid.uuid4())} for t, v in DEFAULT_DIRECTIONS])


@register_setting(icon="home")
class SiteSettings(BaseSiteSetting):
    """Church details used across the site: header, footer, visit page."""

    name = models.CharField(max_length=120, default="Brno International Christian Fellowship")
    short_name = models.CharField(max_length=30, default="BICF")
    tagline = models.CharField(max_length=120, default="Paths that cross in Brno")
    intro = models.TextField(default="We are an English-speaking church in Brno, made up of people who have come from near and far. We are an open group and invite anyone and everyone to join us.")
    mission = models.TextField(default="The mission of BICF is to honor God by helping people grow deeper in their spiritual walk, sharing the good news of Jesus Christ, and equipping people to serve the community.")
    service_day = models.CharField(max_length=20, choices=DAYS, default="Sunday")
    service_time = models.CharField(max_length=5, default="17:00", help_text="24-hour time, e.g. 17:00")
    venue = models.CharField(max_length=120, default="Maják Center")
    address = models.CharField(max_length=200, default="Dusíkova 5, 638 00 Brno")
    area = models.CharField(max_length=120, default="Brno-Lesná")
    map_url = models.URLField(max_length=500, default="https://mapy.cz/zakladni?q=Dus%C3%ADkova%205%2C%20Brno")
    email = models.EmailField(default="we-are@bicf.cz")
    facebook = models.URLField(max_length=500, blank=True, default="https://www.facebook.com/BrnoInternationalChristianFellowship")
    youtube = models.URLField(max_length=500, blank=True, default="https://www.youtube.com/@bICFBRNO")
    instagram = models.URLField(max_length=500, blank=True, default="https://www.instagram.com/bicf_brno/")
    directions = StreamField([("direction", DirectionBlock())], blank=True, default=default_directions)

    @property
    def is_majak(self):
        # The illustrated walk only applies to this venue.
        return self.address.split(",")[0].strip().casefold() in {"dusíkova 5", "dusíkova 824/5"}

    panels = [
        MultiFieldPanel([FieldPanel("name"), FieldPanel("short_name"), FieldPanel("tagline"), FieldPanel("intro"), FieldPanel("mission")], heading="Who we are"),
        MultiFieldPanel([FieldPanel("service_day"), FieldPanel("service_time"), FieldPanel("venue"), FieldPanel("address"), FieldPanel("area"), FieldPanel("map_url")], heading="Sunday service"),
        MultiFieldPanel([FieldPanel("email"), FieldPanel("youtube"), FieldPanel("instagram"), FieldPanel("facebook")], heading="Contact"),
        FieldPanel("directions", heading="Directions on the visit page"),
    ]

    class Meta:
        verbose_name = "Church details"


MENU_BLOCKS = [("page", wagtail_blocks.PageChooserBlock(label="Page"))]


@register_setting(icon="list-ul")
class MenuSettings(BaseSiteSetting):
    """Which pages appear in which menu, in order — all on one screen."""

    join_in = StreamField(MENU_BLOCKS, blank=True, verbose_name="Join in",
                          help_text="Shown in the menu, the footer and beside pages in this list.")
    who_we_are = StreamField(MENU_BLOCKS, blank=True, verbose_name="Who we are",
                             help_text="Shown in the menu, the footer and beside pages in this list.")
    more = StreamField(MENU_BLOCKS, blank=True, verbose_name="More (top bar)",
                       help_text="The drop-down at the end of the top bar. It hides itself when empty.")

    panels = [
        HelpPanel(content="Drag pages to reorder them. Unpublished or deleted pages are left out automatically."),
        FieldPanel("join_in"),
        FieldPanel("who_we_are"),
        FieldPanel("more"),
    ]

    class Meta:
        verbose_name = "Menus"

    @staticmethod
    def pages_in(stream):
        seen, pages = set(), []
        for child in stream:
            page = child.value
            if page is None or page.pk in seen or not page.live:
                continue
            seen.add(page.pk)
            pages.append(page)
        return pages

    def section_of(self, page):
        """'join-in' / 'who-we-are' if the page is in that list."""
        for key, stream in (("join-in", self.join_in), ("who-we-are", self.who_we_are)):
            if any(p.pk == page.pk for p in self.pages_in(stream)):
                return key
        return None


# ---------------------------------------------------------------- snippets

class Group(models.Model):
    """A weekly group or gathering, listed on the home and This week pages."""

    slug = models.SlugField(max_length=100, unique=True, help_text="A short id, e.g. young-adults. Used by the content import.")
    name = models.CharField(max_length=120)
    day = models.CharField(max_length=10, choices=DAYS)
    time = models.CharField(max_length=40, help_text="e.g. 19:00 or 18:00–20:00 or Time varies")
    frequency = models.CharField(max_length=60, default="Every week")
    place = models.CharField(max_length=120)
    audience = models.CharField(max_length=120)
    contact = models.CharField(max_length=120, blank=True)
    description = models.TextField()
    image = image_field()
    page = models.ForeignKey(Page, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             help_text="The page people go to from the list. Leave empty to send them to the schedule or contact page.")
    sort_order = models.IntegerField(default=50, help_text="Lower numbers come first among groups at the same time.")

    panels = [
        FieldPanel("name"), FieldPanel("slug"),
        MultiFieldPanel([FieldPanel("day"), FieldPanel("time"), FieldPanel("frequency"), FieldPanel("place")], heading="When and where"),
        FieldPanel("audience"), FieldPanel("contact"), FieldPanel("description"), FieldPanel("image"), FieldPanel("page"), FieldPanel("sort_order"),
    ]
    search_fields = [index.SearchField("name"), index.AutocompleteField("name")]

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = "weekly group"

    def __str__(self):
        return f"{self.name} ({self.day})"

    def url_or(self, fallback):
        if self.page_id and self.page and self.page.live and self.page.url:
            return self.page.url
        return fallback


class ContactMessage(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True, db_index=True, editable=False)
    name = models.CharField(max_length=200)
    email = models.EmailField(max_length=254)
    topic = models.CharField(max_length=100)
    message = models.TextField()
    page = models.ForeignKey(Page, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "contact message"

    def __str__(self):
        return f"{self.topic} — {self.name}"


class PrayerRequest(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    request = models.TextField()
    name = models.CharField(max_length=200, blank=True)
    email = models.EmailField(max_length=254, blank=True)
    page = models.ForeignKey(Page, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "prayer request"

    def __str__(self):
        return f"Prayer request {self.created_at:%d %b %Y %H:%M}" if self.created_at else "Prayer request"


class ImportRecord(models.Model):
    """What import_content created, so repeat imports never overwrite volunteer edits."""

    key = models.CharField(max_length=200, unique=True)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.BigIntegerField()
    source_hash = models.CharField(max_length=64)
    state_hash = models.CharField(max_length=64, blank=True)
    revision_id = models.BigIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]

    def __str__(self):
        return self.key

    def get_object(self):
        model = self.content_type.model_class()
        if model is None:
            return None
        if issubclass(model, Page):
            page = Page.objects.filter(pk=self.object_id).first()
            return page.specific if page else None
        return model._default_manager.filter(pk=self.object_id).first()


# ---------------------------------------------------------------- pages

class CrossroadsPage(Page):
    """Shared helpers for every Crossroads page type."""

    class Meta:
        abstract = True

    @property
    def meta_description(self):
        return getattr(self, "summary", "") or ""

    @property
    def meta_image(self):
        return getattr(self, "image", None)


class HomePage(CrossroadsPage):
    is_creatable = True
    body = StreamField(HomeStreamBlock(), blank=True, help_text="Add, remove and drag sections to reorder the home page.")
    highlight_mode = models.CharField(max_length=12, default="auto", choices=[
        ("auto", "Automatic — community photo, next event, newsletter and article"),
        ("manual", "Choose cards below"), ("hidden", "Hide highlights"),
    ])
    highlights = StreamField(AppHighlights(), blank=True, help_text=(
        "Choose cards above to use this list. Drag to reorder. Only public, current items appear. "
        "Use the App home preview, then publish Home to update the app."))

    content_panels = Page.content_panels + [FieldPanel("body")]
    edit_handler = TabbedInterface([
        ObjectList(content_panels, heading="Content"),
        ObjectList([FieldPanel("highlight_mode"), FieldPanel("highlights")], heading="App highlights"),
        ObjectList(Page.promote_panels, heading="Promote"),
        ObjectList(Page.settings_panels, heading="Settings"),
    ])
    parent_page_types = ["wagtailcore.Page"]
    max_count = 1

    class Meta:
        verbose_name = "home page"

    @property
    def preview_modes(self):
        return [("", "Website"), ("app", "App home")]

    def serve_preview(self, request, mode_name):
        if mode_name == "app":
            from bulletin.views import render_home
            return render_home(request, self)
        return super().serve_preview(request, mode_name)

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["has_hero"] = any(block.block_type == "hero" for block in self.body)
        return context


class StandardPage(CrossroadsPage):
    """A ministry or information page, optionally with the contact form or prayer box."""

    FORM_CHOICES = [("", "No form"), ("contact", "Contact form"), ("prayer", "Prayer box")]

    is_creatable = True
    summary = models.TextField(blank=True, help_text="One or two sentences under the title, also used by search engines.")
    image = image_field("The photo beside the title.")
    body = StreamField(ContentStreamBlock(), blank=True)
    form = models.CharField(max_length=20, choices=FORM_CHOICES, blank=True, default="",
                            help_text="Show the contact form or the prayer box under the text.")

    content_panels = Page.content_panels + [FieldPanel("summary"), FieldPanel("image"), FieldPanel("body"), FieldPanel("form")]
    search_fields = Page.search_fields + [index.SearchField("summary"), index.SearchField("body")]
    parent_page_types = ["church.HomePage", "church.StandardPage"]

    class Meta:
        verbose_name = "page"

    def get_visitor_form_class(self):
        return FORMS.get(self.form)

    def form_was_sent(self, token):
        """True only for a signed, recent token issued after this page's form was saved."""
        if not token:
            return False
        try:
            data = signing.loads(token, salt=FORM_SENT_SALT, max_age=FORM_SENT_MAX_AGE)
        except signing.BadSignature:
            return False
        return data == {"p": self.pk, "f": self.form}

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        menus = settings_for(MenuSettings, request)
        section = menus.section_of(self)
        context["section"] = section
        context["section_label"] = {"join-in": "Join in", "who-we-are": "Who we are"}.get(section, "")
        context["siblings"] = (MenuSettings.pages_in(menus.join_in if section == "join-in" else menus.who_we_are)
                               if section else [])
        return context

    def serve(self, request, *args, **kwargs):
        form_class = self.get_visitor_form_class()
        if form_class is None:
            return super().serve(request, *args, **kwargs)
        if self.form in settings.CHURCH_CLOSED_FORMS:
            context = self.get_context(request, *args, **kwargs)
            context["preview_form"] = True
            return TemplateResponse(request, self.get_template(request, *args, **kwargs), context,
                                    status=405 if request.method == "POST" else 200)
        sent = False
        if request.method == "POST" and not getattr(request, "is_preview", False):
            form = form_class(request.POST)
            if form.is_valid():
                form.save(page=self)  # committed before we say anything was sent
                token = signing.dumps({"p": self.pk, "f": self.form}, salt=FORM_SENT_SALT)
                return redirect(f"{request.path}?{urlencode({'sent': token})}#form")
        else:
            sent = self.form_was_sent(request.GET.get("sent", ""))
            form = form_class(initial=form_class.initial_from(request.GET))
        context = self.get_context(request, *args, **kwargs)
        context.update(form=form, form_sent=sent)
        response = TemplateResponse(request, self.get_template(request, *args, **kwargs), context)
        add_never_cache_headers(response)
        return response


class VisitPage(CrossroadsPage):
    is_creatable = True
    lead = models.TextField(blank=True, help_text="Leave empty to describe the service time and place from Church details.")
    image = image_field()
    directions_heading = models.CharField(max_length=80, default="Finding Maják")
    meet_heading = models.CharField(max_length=100, default="Rather not walk in alone?")
    meet_text = models.TextField(blank=True, default="Tell us when you’re coming and someone will meet you at the Haškova stop and walk over with you.")
    meet_image = image_field()
    meet_image_alt = models.CharField(max_length=200, blank=True, default="People singing and smiling together during worship")
    meet_button = models.CharField(max_length=60, default="Ask someone to meet me")
    meet_page = models.ForeignKey(Page, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                  help_text="Usually the contact page. The form opens with “Please meet me” chosen.")
    faq_heading = models.CharField(max_length=80, default="Good questions")
    faqs = StreamField([("faq", FAQBlock())], blank=True)

    content_panels = Page.content_panels + [
        FieldPanel("lead"), FieldPanel("image"), FieldPanel("directions_heading"),
        HelpPanel(content="The directions themselves are in Settings › Church details."),
        MultiFieldPanel([FieldPanel("meet_heading"), FieldPanel("meet_text"), FieldPanel("meet_image"), FieldPanel("meet_image_alt"),
                         FieldPanel("meet_button"), FieldPanel("meet_page")], heading="Meet me"),
        FieldPanel("faq_heading"), FieldPanel("faqs"),
    ]
    parent_page_types = ["church.HomePage"]
    max_count = 1

    class Meta:
        verbose_name = "visit page"

    @property
    def meta_description(self):
        return self.lead or self.default_lead(settings_for(SiteSettings))

    @staticmethod
    def default_lead(s):
        return (f"Every {s.service_day} at {queries.friendly_time(s.service_time)} at the {s.venue}, {s.address}. "
                "Here’s how to find us and what to expect.")

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["lead"] = self.lead or self.default_lead(settings_for(SiteSettings, request))
        return context

    def meet_url(self):
        if self.meet_page and self.meet_page.live and self.meet_page.url:
            return self.meet_page.url + "?topic=meet#form"
        return ""


class WeekPage(CrossroadsPage):
    is_creatable = True
    lead = models.TextField(blank=True, default="Sunday is where everyone meets. During the week, paths cross in smaller groups, in homes, online and out on the trails.")
    groups_heading = models.CharField(max_length=60, default="Every week")
    events_heading = models.CharField(max_length=60, default="Events")
    signups_heading = models.CharField(max_length=60, default="Sign-up sheets")

    content_panels = Page.content_panels + [
        FieldPanel("lead"), FieldPanel("groups_heading"), FieldPanel("events_heading"), FieldPanel("signups_heading"),
        HelpPanel(content="Groups are edited under Weekly groups. Add events with Events › New event. "
                          "Sign-up sheets come from event registration."),
    ]
    parent_page_types = ["church.HomePage"]
    subpage_types = ["church.EventPage"]
    max_count = 1

    class Meta:
        verbose_name = "this week page"

    @property
    def meta_description(self):
        return "Weekly groups, upcoming events and sign-up sheets at BICF."

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["groups"] = queries.sorted_groups()
        context["events"] = queries.upcoming_events(parent=self)
        context["signups"] = queries.signup_events(upcoming_only=True)
        return context


class EventPageForm(WagtailAdminPageForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "signup_slug" in self.fields:
            current = self.initial.get("signup_slug") or getattr(self.instance, "signup_slug", "")
            choices = [("", "No sign-up sheet")] + queries.signup_choices()
            if current and current not in dict(choices):
                choices.append((current, f"{current} (not found)"))
            self.fields["signup_slug"] = forms.ChoiceField(
                choices=choices, required=False, label="Sign-up sheet",
                help_text="Attach a sign-up sheet set up by the event organizers. The date, time and place then "
                          "come from the sheet.")
            sheet = self.instance.sheet if current else None
            if sheet and not sheet.standalone:
                for name in ("date", "time", "location"):
                    if name in self.fields:
                        self.fields[name].disabled = True
                        self.fields[name].help_text = "Comes from the sign-up sheet. Change it under Events."


class EventPage(CrossroadsPage):
    """A public event listing. Registration itself lives at /signup/<slug>/."""

    is_creatable = True
    date = models.DateField()
    time = models.CharField(max_length=80, help_text="e.g. 17:00, after the service, or Friday 18:00 to Sunday 14:00")
    location = models.CharField(max_length=160)
    summary = models.TextField(max_length=400)
    image = image_field()
    body = StreamField(ContentStreamBlock(), blank=True)
    signup_slug = models.CharField(max_length=100, blank=True, verbose_name="sign-up sheet")
    called_off = models.BooleanField(default=False, verbose_name="canceled",
                                     help_text="Keeps the event listed, clearly marked as canceled.")
    is_sample = models.BooleanField(default=False, verbose_name="sample event",
                                    help_text="Marks example content so visitors can tell it is not a real event.")

    base_form_class = EventPageForm
    content_panels = Page.content_panels + [
        MultiFieldPanel([date_panel("date"), FieldPanel("time"), FieldPanel("location")], heading="When and where"),
        FieldPanel("summary"), FieldPanel("image"), FieldPanel("body"), FieldPanel("signup_slug"), FieldPanel("called_off"), FieldPanel("is_sample"),
    ]
    search_fields = Page.search_fields + [index.SearchField("summary"), index.FilterField("date")]
    parent_page_types = ["church.WeekPage"]
    subpage_types = []

    class Meta:
        verbose_name = "event"

    @cached_property
    def sheet(self):
        return queries.sheets_for([self.signup_slug]).get(self.signup_slug)

    @property
    def canceled(self):
        return self.called_off or bool(self.sheet and self.sheet.is_canceled)

    @property
    def signup_open(self):
        return bool(self.sheet and not self.canceled and self.sheet.registration_open())

    @property
    def signup_url(self):
        return queries.signup_url(self.signup_slug)

    def follow_sheet(self):
        """The signup sheet decides the date, time and place. Returns the fields that moved."""
        sheet = self.sheet
        if not sheet or sheet.standalone:
            return []
        wanted = {"date": sheet.local_starts_at.date(), "time": sheet.time_label[:80]}
        if sheet.location:
            wanted["location"] = sheet.location[:160]
        moved = [name for name, value in wanted.items() if getattr(self, name) != value]
        for name in moved:
            setattr(self, name, wanted[name])
        return moved

    def clean(self):
        super().clean()
        self.__dict__.pop("sheet", None)  # the attached sheet may just have been changed
        self.follow_sheet()


class ThoughtIndexPage(CrossroadsPage):
    is_creatable = True
    lead = models.TextField(blank=True, default="Short reflections from people in our church, on faith, Brno and life in between.")

    content_panels = Page.content_panels + [FieldPanel("lead")]
    parent_page_types = ["church.HomePage"]
    subpage_types = ["church.ThoughtPage", "church.NewsletterPage"]
    max_count = 1

    class Meta:
        verbose_name = "going deeper index"

    @property
    def meta_description(self):
        return "Short reflections from the BICF community."

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["thoughts"] = ThoughtPage.objects.live().public().child_of(self).order_by("-date", "-pk").select_related("image")
        return context


class ReadingPage(CrossroadsPage):
    is_creatable = True
    date = models.DateField(default=queries.prague_today)
    author = models.CharField(max_length=120)
    excerpt = models.TextField(max_length=500)
    image = image_field()
    scripture = models.TextField(blank=True, help_text="A Bible verse shown above the text.")
    body = StreamField(ReadingStreamBlock(), blank=True, help_text="Add text, photos, link previews, events and signup sheets.")

    content_panels = Page.content_panels + [
        date_panel("date"), FieldPanel("author"), FieldPanel("excerpt"), FieldPanel("image"), FieldPanel("scripture"), FieldPanel("body"),
    ]
    search_fields = Page.search_fields + [index.SearchField("excerpt"), index.SearchField("body")]
    parent_page_types = ["church.ThoughtIndexPage"]
    subpage_types = []

    class Meta:
        abstract = True

    @property
    def meta_description(self):
        return self.excerpt


class ThoughtPage(ReadingPage):
    kind = "Article"

    class Meta:
        verbose_name = "article"


class NewsletterPage(ReadingPage):
    kind = "Newsletter"
    template = "church/thought_page.html"

    class Meta:
        verbose_name = "Friday newsletter"
