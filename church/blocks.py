"""StreamField sections for the Crossroads design.

Volunteers choose, fill in and reorder these sections. Fonts, colours,
spacing and heading levels stay fixed in the block templates, so every
page keeps the Crossroads look. Each block has a preview for the block
picker in the editor.
"""

from wagtail import blocks
from wagtail.images.blocks import ImageChooserBlock

from . import queries

PROSE_FEATURES = ["h2", "h3", "bold", "italic", "link", "ol", "ul", "blockquote", "hr"]
SECTION_FEATURES = ["h3", "bold", "italic", "link", "ol", "ul"]
POSITION_HELP = "Which part of the photo stays in view when it is cropped, e.g. “50% 40%” (across, down)."


class LinkValue(blocks.StructValue):
    @property
    def href(self):
        page = self.get("page")
        if page is not None and getattr(page, "live", False):
            url = page.url
            if url:
                return url
        url = (self.get("url") or "").strip()
        if url.startswith(("/", "#", "https://", "http://", "mailto:", "tel:")) and not url.startswith("//") and "\\" not in url:
            return url
        return ""


class LinkBlock(blocks.StructBlock):
    label = blocks.CharBlock(required=False, max_length=80)
    page = blocks.PageChooserBlock(required=False, help_text="Link to a page on this site…")
    url = blocks.CharBlock(required=False, max_length=300, help_text="…or type an address, e.g. /week/ or https://…")

    class Meta:
        value_class = LinkValue
        icon = "link"
        form_classname = "struct-block crossroads-link"


class SectionBlock(blocks.StructBlock):
    """Base for full-width home page sections."""

    class Meta:
        preview_template = "church/blocks/preview.html"


# ---------- home page sections ----------

QUARTER_DEFAULTS = [
    {"letter": "B", "word": "Brno", "note": "The city we live in and pray for, whether we’re here for a semester or for good.",
     "alt": "Friends from church taking a selfie at the Brno Christmas market", "url": "/new-to-bicf/", "position": "50% 40%"},
    {"letter": "I", "word": "International", "note": "People from every continent, worshipping together in English.",
     "alt": "A big group of the BICF family standing together at the front of the hall", "url": "/our-story/", "position": "50% 70%"},
    {"letter": "C", "word": "Christian", "note": "Following Jesus together, and helping each other grow deeper in faith.",
     "alt": "The congregation standing and singing during Sunday worship", "url": "/what-we-believe/", "position": "50% 45%"},
    {"letter": "F", "word": "Fellowship", "note": "Small groups through the week, a young adults community, and friends for the road.",
     "alt": "Young adults from church on a bowling night", "url": "/week/", "position": "50% 55%"},
]


class QuarterBlock(blocks.StructBlock):
    letter = blocks.CharBlock(max_length=2)
    word = blocks.CharBlock(max_length=40)
    note = blocks.TextBlock(required=False, max_length=200)
    image = ImageChooserBlock(required=False)
    alt = blocks.CharBlock(required=False, max_length=200, label="Photo description",
                           help_text="Describe the photo for people who can’t see it.")
    page = blocks.PageChooserBlock(required=False)
    url = blocks.CharBlock(required=False, max_length=300)
    position = blocks.RegexBlock(regex=r"^\d{1,3}% \d{1,3}%$", required=False, default="50% 50%",
                                 help_text=POSITION_HELP, error_messages={"invalid": "Use two percentages, e.g. 50% 40%."})

    class Meta:
        value_class = LinkValue
        icon = "image"


class HeroBlock(SectionBlock):
    title = blocks.CharBlock(max_length=60, default="Paths that cross")
    highlight = blocks.CharBlock(required=False, max_length=40, default="in Brno.", help_text="Shown in blue after the title.")
    intro = blocks.TextBlock(required=False, help_text="Leave empty to use the introduction from Site settings.")
    primary = LinkBlock(label="Main button", default={"label": "Plan your first Sunday", "url": "/visit/"})
    secondary = LinkBlock(label="Second button", default={"label": "What’s on", "url": "/week/"})
    quarters = blocks.ListBlock(QuarterBlock(), min_num=4, max_num=4, default=QUARTER_DEFAULTS,
                                help_text="The four quarters of the cross: B, I, C and F.")

    class Meta:
        template = "church/blocks/hero.html"
        icon = "pick"
        label = "Hero: the four quarters"
        description = "The big title and the B · I · C · F photo cross. Use once, at the top."
        preview_value = {"title": "Paths that cross", "highlight": "in Brno.", "quarters": QUARTER_DEFAULTS,
                         "primary": {"label": "Plan your first Sunday", "url": "/visit/"},
                         "secondary": {"label": "What’s on", "url": "/week/"}}


class FactBlock(blocks.StructBlock):
    label = blocks.CharBlock(max_length=30)
    big = blocks.CharBlock(max_length=60)
    text = blocks.TextBlock(required=False, max_length=240)


FACT_DEFAULTS = [
    {"label": "When", "big": "Sundays, 17:00", "text": "Come a little early if it’s your first time."},
    {"label": "Where", "big": "Maják Center", "text": "Dusíkova 5, 638 00 Brno, Brno-Lesná."},
    {"label": "Language", "big": "English", "text": "And we love to hear many other languages in times of fellowship."},
    {"label": "Kids", "big": "Welcome", "text": "A nursery, toddlers’ Sunday school, and a children’s ministry for ages 4 to 15."},
]


class FactsBlock(SectionBlock):
    heading = blocks.CharBlock(max_length=80, default="Your first Sunday, in four parts")
    facts = blocks.ListBlock(FactBlock(), min_num=1, max_num=4, default=FACT_DEFAULTS)
    link = LinkBlock(default={"label": "Directions and a map", "url": "/visit/"})

    class Meta:
        template = "church/blocks/facts.html"
        icon = "list-ul"
        label = "Four facts in a cross"
        description = "Up to four short facts, divided by the blue cross."
        preview_value = {"heading": "Your first Sunday, in four parts", "facts": FACT_DEFAULTS,
                         "link": {"label": "Directions and a map", "url": "/visit/"}}


MISSION_POINTS = ["Grow deeper", "Share the good news", "Serve the community"]


class MissionBlock(SectionBlock):
    label = blocks.CharBlock(max_length=60, default="Why we’re here")
    text = blocks.TextBlock(required=False, help_text="Leave empty to use the mission from Site settings.")
    points = blocks.ListBlock(blocks.CharBlock(max_length=60), max_num=5, default=MISSION_POINTS)
    link = LinkBlock(default={"label": "What we believe", "url": "/what-we-believe/"})

    class Meta:
        template = "church/blocks/mission.html"
        icon = "openquote"
        label = "Mission (blue)"
        description = "The mission statement on blue, with a short list."
        preview_value = {"label": "Why we’re here", "points": MISSION_POINTS,
                         "link": {"label": "What we believe", "url": "/what-we-believe/"}}


class WeeklyGroupsBlock(SectionBlock):
    heading = blocks.CharBlock(max_length=60, default="During the week")
    include_sunday = blocks.BooleanBlock(required=False, default=False, help_text="Also list the Sunday service.")
    link = LinkBlock(default={"label": "Full schedule", "url": "/week/"})

    def get_context(self, value, parent_context=None):
        context = super().get_context(value, parent_context=parent_context)
        context["groups"] = queries.sorted_groups(include_sunday=bool(value.get("include_sunday")))
        context["fallback_url"] = value["link"].href if value.get("link") else ""
        return context

    class Meta:
        template = "church/blocks/weekly_groups.html"
        icon = "date"
        label = "Weekly groups"
        description = "The weekly groups, kept up to date from Snippets › Weekly groups."
        preview_value = {"heading": "During the week", "link": {"label": "Full schedule", "url": "/week/"}}


class UpcomingEventsBlock(SectionBlock):
    heading = blocks.CharBlock(max_length=60, default="Coming up")
    count = blocks.IntegerBlock(min_value=1, max_value=12, default=3, help_text="How many events to show.")
    link = LinkBlock(default={"label": "All events", "url": "/week/"})

    def get_context(self, value, parent_context=None):
        context = super().get_context(value, parent_context=parent_context)
        context["events"] = queries.upcoming_events(limit=value.get("count") or 3)
        return context

    class Meta:
        template = "church/blocks/upcoming_events.html"
        icon = "calendar"
        label = "Upcoming events"
        description = "The next few events from This week, soonest first. Past events drop off automatically."
        preview_value = {"heading": "Coming up", "count": 3, "link": {"label": "All events", "url": "/week/"}}


class LatestThoughtBlock(SectionBlock):
    label = blocks.CharBlock(max_length=60, default="From Going deeper")
    link = LinkBlock(default={"label": "More reflections", "url": "/thoughts/"})

    def get_context(self, value, parent_context=None):
        context = super().get_context(value, parent_context=parent_context)
        context["thought"] = queries.latest_thought()
        return context

    class Meta:
        template = "church/blocks/latest_thought.html"
        icon = "doc-full"
        label = "Latest reflection"
        description = "The newest post from Going deeper, with its Bible verse."
        preview_value = {"label": "From Going deeper", "link": {"label": "More reflections", "url": "/thoughts/"}}


class PrayerCallBlock(SectionBlock):
    title = blocks.CharBlock(max_length=80, default="Where can we pray for you?")
    text = blocks.TextBlock(required=False, default="Fill in the prayer box and our team will be praying for you. Your name and email are optional.")
    link = LinkBlock(default={"label": "Open the prayer box", "url": "/prayer-box/"})

    class Meta:
        template = "church/blocks/prayer_call.html"
        icon = "help"
        label = "Prayer box invitation"
        description = "A dark band with the cross, inviting people to the prayer box."
        preview_value = {"title": "Where can we pray for you?",
                         "text": "Fill in the prayer box and our team will be praying for you. Your name and email are optional.",
                         "link": {"label": "Open the prayer box", "url": "/prayer-box/"}}


BACKGROUNDS = [("", "Paper"), ("tint", "Light blue"), ("blue", "Blue")]


class TextSectionBlock(SectionBlock):
    heading = blocks.CharBlock(max_length=100)
    body = blocks.RichTextBlock(features=SECTION_FEATURES)
    background = blocks.ChoiceBlock(choices=BACKGROUNDS, required=False, default="")

    class Meta:
        template = "church/blocks/text_section.html"
        icon = "pilcrow"
        label = "Heading and text"
        description = "A heading and a few paragraphs across the page."
        preview_value = {"heading": "A heading", "body": "<p>A few sentences about this part of church life.</p>"}


class ImageTextBlock(SectionBlock):
    heading = blocks.CharBlock(max_length=100)
    text = blocks.RichTextBlock(features=SECTION_FEATURES)
    image = ImageChooserBlock(required=False)
    alt = blocks.CharBlock(required=False, max_length=200, label="Photo description")
    link = LinkBlock()
    background = blocks.ChoiceBlock(choices=[("blue", "Blue"), ("", "Paper")], required=False, default="blue")

    class Meta:
        template = "church/blocks/image_text.html"
        icon = "image"
        label = "Photo and text"
        description = "A framed photo beside a heading, text and a button."
        preview_value = {"heading": "Rather not walk in alone?", "background": "blue",
                         "text": "<p>Tell us when you’re coming and someone will meet you.</p>",
                         "link": {"label": "Ask someone to meet me", "url": "/contact/"}}


class HomeStreamBlock(blocks.StreamBlock):
    hero = HeroBlock()
    facts = FactsBlock()
    mission = MissionBlock()
    weekly_groups = WeeklyGroupsBlock()
    upcoming_events = UpcomingEventsBlock()
    latest_thought = LatestThoughtBlock()
    prayer = PrayerCallBlock()
    text = TextSectionBlock()
    image_text = ImageTextBlock()

    class Meta:
        block_counts = {"hero": {"max_num": 1}}


# ---------- blocks inside a page's text column ----------

class ProseBlock(blocks.StructBlock):
    class Meta:
        preview_template = "church/blocks/preview_prose.html"


class FigureBlock(ProseBlock):
    image = ImageChooserBlock()
    alt = blocks.CharBlock(required=False, max_length=200, label="Photo description",
                           help_text="Describe the photo for people who can’t see it. Leave empty if it is decoration.")
    caption = blocks.CharBlock(required=False, max_length=250)

    class Meta:
        template = "church/blocks/figure.html"
        icon = "image"
        label = "Photo"
        description = "A photo across the text column, with an optional caption."


class QuoteBlock(ProseBlock):
    text = blocks.TextBlock()
    source = blocks.CharBlock(required=False, max_length=120, help_text="e.g. Jeremiah 29:12")

    class Meta:
        template = "church/blocks/quote.html"
        icon = "openquote"
        label = "Quote or Bible verse"
        description = "A quotation set beside the blue cross."
        preview_value = {"text": "Then you will call upon me and come and pray to me, and I will hear you.", "source": "Jeremiah 29:12"}


class EventListBlock(ProseBlock):
    heading = blocks.CharBlock(max_length=80, default="Coming up")
    count = blocks.IntegerBlock(min_value=1, max_value=12, default=3)

    def get_context(self, value, parent_context=None):
        context = super().get_context(value, parent_context=parent_context)
        context["events"] = queries.upcoming_events(limit=value.get("count") or 3)
        return context

    class Meta:
        template = "church/blocks/event_list.html"
        icon = "calendar"
        label = "Upcoming events"
        description = "The next events from This week, with dates set in the cross."
        preview_value = {"heading": "Coming up", "count": 3}


class SignupBlock(ProseBlock):
    signup = blocks.ChoiceBlock(choices=queries.signup_choices, label="Sign-up sheet",
                                help_text="Sign-up sheets are set up by event organizers.")
    heading = blocks.CharBlock(required=False, max_length=100, help_text="Leave empty to use the sign-up sheet’s title.")
    text = blocks.TextBlock(required=False, max_length=400)
    label = blocks.CharBlock(max_length=40, default="Sign up", label="Button text")

    def get_context(self, value, parent_context=None):
        context = super().get_context(value, parent_context=parent_context)
        slug = value.get("signup")
        event = next((e for e in queries.signup_events() if e.slug == slug), None)
        context["event"] = event
        context["href"] = queries.signup_url(slug)
        return context

    class Meta:
        template = "church/blocks/signup.html"
        icon = "form"
        label = "Sign-up sheet"
        description = "A card linking to an event’s sign-up sheet."
        preview_value = {"heading": "Help at Carols by candlelight", "text": "Choose a job that suits you.", "label": "Sign up"}


class ButtonBlock(LinkBlock):
    style = blocks.ChoiceBlock(choices=[("", "Blue button"), ("line", "Outline button"), ("arrow", "Text link with arrow")],
                               required=False, default="")

    class Meta:
        template = "church/blocks/button.html"
        icon = "link"
        label = "Button"
        preview_template = "church/blocks/preview_prose.html"
        description = "A button linking to a page or address."
        preview_value = {"label": "Plan a visit", "url": "/visit/", "style": ""}


class ContentStreamBlock(blocks.StreamBlock):
    paragraph = blocks.RichTextBlock(features=PROSE_FEATURES, icon="pilcrow", label="Text",
                                     template="church/blocks/paragraph.html",
                                     preview_template="church/blocks/preview_prose.html",
                                     preview_value="<p>Thanks for taking a moment to let us greet you.</p>",
                                     description="Paragraphs, headings, lists and links.")
    image = FigureBlock()
    quote = QuoteBlock()
    events = EventListBlock()
    signup = SignupBlock()
    button = ButtonBlock()


class LinkCardBlock(ProseBlock):
    title = blocks.CharBlock(max_length=120)
    url = blocks.URLBlock(max_length=500, help_text="Paste the public web address.")
    description = blocks.CharBlock(required=False, max_length=250)
    image = ImageChooserBlock(required=False)

    class Meta:
        template = "church/blocks/link_card.html"
        icon = "link"
        label = "Link preview"
        description = "Embed a link with your own title, description and optional photo."
        preview_value = {"title": "BICF in Brno", "url": "https://www.bicf.cz/"}


class ReadingStreamBlock(ContentStreamBlock):
    link_card = LinkCardBlock()


class FeatureImage(blocks.StructBlock):
    image = ImageChooserBlock(required=False, help_text="Optional cover instead of the original photo.")
    alt = blocks.CharBlock(required=False, label="Photo description", max_length=180)


class AppHighlights(blocks.StreamBlock):
    photo = blocks.StructBlock([
        ("image", ImageChooserBlock()),
        ("alt", blocks.CharBlock(max_length=180, label="Photo description")),
        ("title", blocks.CharBlock(max_length=80, label="Caption")),
        ("url", blocks.URLBlock(required=False, label="Optional web link")),
    ], icon="image", label="Photo")
    page = blocks.StructBlock([
        ("page", blocks.PageChooserBlock(page_type=["church.EventPage", "church.ThoughtPage", "church.NewsletterPage"])),
        ("cover", FeatureImage()),
    ], icon="doc-full", label="Article, newsletter or event")
    sheet = blocks.StructBlock([
        ("signup", blocks.ChoiceBlock(choices=queries.signup_choices, label="Signup sheet")),
        ("cover", FeatureImage()),
    ], icon="form", label="Event or signup sheet")


class DirectionBlock(blocks.StructBlock):
    step = blocks.CharBlock(max_length=80)
    detail = blocks.TextBlock(max_length=400)

    class Meta:
        icon = "site"


class FAQBlock(blocks.StructBlock):
    question = blocks.CharBlock(max_length=160)
    answer = blocks.TextBlock()

    class Meta:
        icon = "help"
        label = "Question"
