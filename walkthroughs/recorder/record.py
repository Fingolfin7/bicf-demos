"""Record the volunteer walkthroughs.

    .venv/Scripts/python walkthroughs/recorder/record.py            every video
    .venv/Scripts/python walkthroughs/recorder/record.py 05 07      only these

Everything happens on copies of db.sqlite3 with made-up people. The hosted site is never touched.
"""
import asyncio, inspect, os, re, shutil, subprocess, sys
from datetime import date, timedelta

from playwright.async_api import async_playwright

from studio import CURSOR, H, PASSWORD, ROOT, W, WORK, Recorder, Server, speak

DAY = date.today() + timedelta(days=21)
DAY += timedelta(days=(5 - DAY.weekday()) % 7)  # a Saturday about three weeks away
NEXT = DAY + timedelta(days=28)
LONG = f"{DAY:%A} {DAY.day} {DAY:%B}"
PHOTOS = WORK / "photos"

SEED = f'''
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo
from django.contrib.auth.models import Group, User
from church.models import EventPage, WeekPage
from events import services
from events.models import Event, FormField, Slot
stage = %d
for name, group in (("volunteer", "Editors"), ("organizer", "Event organizers"), ("owner", None)):
    user, _ = User.objects.get_or_create(username=name + "@example.test", defaults=dict(email=name + "@example.test"))
    user.set_password("{PASSWORD}"); user.is_active = True; user.is_staff = user.is_superuser = group is None; user.save()
    if group: user.groups.set([Group.objects.get(name=group)])
if stage:
    start = datetime({DAY.year}, {DAY.month}, {DAY.day}, 12, 30, tzinfo=ZoneInfo("Europe/Prague"))
    sheet = Event.objects.create(slug="winter-soup-lunch", title="Winter soup lunch", starts_at=start, ends_at=start + timedelta(hours=2),
        location="Maják Center", intro="Bring something warm to share, or come early and help set up.", privacy_purpose="to plan the lunch", is_published=True)
    slots = [Slot.objects.create(event=sheet, label=label, capacity=places, position=i) for i, (label, places) in
             enumerate((("Bring a soup", 3), ("Bring bread or dessert", 4), ("Help set up", 2)))]
    ask = FormField.objects.create(event=sheet, label="What will you bring?")
    people = [("Amara Osei", 0, "Tomato soup"), ("Jonas Weber", 0, "Lentil soup"), ("Priya Nair", 0, "Pumpkin soup"), ("Lucie Dvořáková", 0, "Goulash soup"),
              ("Mateo Ruiz", 1, "Sourdough"), ("Hana Kim", 2, "")]
    for name, slot, answer in people:
        services.register(event=sheet, slot_key=str(slots[slot].key), name=name, email=name.split()[0].lower() + "@example.test",
                          submission_key=uuid4(), consent=True, answers={{str(ask.key): answer}})
if stage > 1:
    page = EventPage(title="Winter soup lunch", date=start.date(), time="12:30", location="Maják Center", signup_slug=sheet.slug,
                     summary="Warm soup, fresh bread and good company after a cold week.")
    WeekPage.objects.first().add_child(instance=page); page.save_revision().publish()
'''


def prepare():
    WORK.mkdir(parents=True, exist_ok=True); PHOTOS.mkdir(exist_ok=True)
    for source, name in (("christmas-choir", "choir-evening"), ("ya-christmas-room", "young-adults-evening"), ("hall-games-night", "games-night")):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(ROOT / f"public/media/bicf/{source}.webp"), str(PHOTOS / f"{name}.jpg")], check=True)
    def run(stage, code):
        env = {**os.environ, "DATABASE_URL": f"sqlite:///{(WORK / f'stage{stage}.sqlite3').as_posix()}", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.Popen([sys.executable, "manage.py", "shell", "-c", code], cwd=ROOT, env=env, stdout=subprocess.DEVNULL)

    shutil.copy(ROOT / "db.sqlite3", WORK / "stage0.sqlite3")
    setup = "from django.core.management import call_command\ncall_command('migrate', interactive=False)\n"
    setup += "\n".join(f"call_command('{name}')" for name in ("setup_church_roles", "setup_event_groups", "seed_friday"))
    assert run(0, setup + SEED % 0).wait() == 0
    for stage in (1, 2):
        shutil.copy(WORK / "stage0.sqlite3", WORK / f"stage{stage}.sqlite3")
    assert not any([job.wait() for job in [run(stage, SEED % stage) for stage in (1, 2)]])


# ---------------------------------------------------------------- shared steps

def menu(r, name):
    return r.page.locator(".sidebar").get_by_role("link", name=name, exact=True).or_(
        r.page.locator(".sidebar").get_by_role("button", name=name, exact=True)).first


async def pick_photo(r, opener, name, title):
    box = r.page.locator(".modal-content")
    await r.click(opener)
    await box.get_by_role("tab", name="Upload").wait_for()
    await r.click(box.get_by_role("tab", name="Upload"))
    await box.locator("input[type=file]").set_input_files(PHOTOS / f"{name}.jpg")
    await r.page.wait_for_timeout(300)
    await r.put(box.locator("[id$=upload-title]"), title)


async def finish_photo(r):
    box = r.page.locator(".modal-content")
    await r.click(box.get_by_role("button", name="Upload"))
    await box.wait_for(state="detached")
    await r.page.wait_for_timeout(500)


async def add_block(r, name, nth=0):
    await r.click(r.page.locator("button.c-sf-add-button").nth(nth))
    await r.page.wait_for_timeout(200)
    await r.click(r.page.get_by_role("option", name=name, exact=True).first)
    await r.page.wait_for_timeout(300)


async def pick_date(r, field, day):
    await r.click(field)
    popup = r.page.locator(".xdsoft_datetimepicker:visible")
    for _ in range((day.year - date.today().year) * 12 + day.month - date.today().month):
        await r.click(popup.locator(".xdsoft_datepicker .xdsoft_next"))
    await r.click(popup.locator(f'.xdsoft_date[data-date="{day.day}"][data-month="{day.month - 1}"][data-year="{day.year}"]').first)
    assert await field.input_value() == str(day)


async def publish(r):
    await r.click(r.page.get_by_role("button", name="More actions").last)
    await r.go(r.page.locator("button[name=action-publish]"))


# ---------------------------------------------------------------- the videos

async def v01_find_your_way(r):
    await r.card("Finding your way around", "Sign in, and where everything lives", "Finding your way around the website editor.")
    await r.say("Go to the website, scroll to the very bottom, and choose Volunteer sign in.", r.goto("/"), r.show(r.page.get_by_role("link", name="Volunteer sign in")))
    await r.say("Sign in with your own email and password. Please never share an account.", r.goto("/review/"),
                r.write(r.page.locator("[name=username]"), "volunteer@example.test"), r.write(r.page.locator("[name=password]"), PASSWORD))
    await r.say("This is the editor. The start screen is empty, so everything begins in the menu on the left.", r.go(r.page.get_by_role("button", name="Sign in")))
    await r.say("Pages holds the website itself. Event listings live inside the page called This week.", r.show(menu(r, "Pages")))
    await r.say("Articles and newsletters is where you write blog posts and the Friday newsletter.", r.show(menu(r, "Articles & newsletters")))
    await r.say("Signup sheets is where you ask people to choose a job, or book a place.", r.show(menu(r, "Signup sheets")))
    await r.say("Weekly groups holds the regular meetings, and Images holds every photo.", r.show(menu(r, "Weekly groups")), r.show(menu(r, "Images")))
    await r.say("Phone alerts, Sunday speakers and the lists of who signed up are on separate screens. They need extra access.")
    await r.say("When you edit a page, the big button only saves a draft. Visitors can't see it yet.", r.goto("/admin/pages/3/edit/"), r.show(r.page.get_by_role("button", name="Save draft")))
    await r.say("To make a change public, click the small arrow beside it, then choose Publish.", r.click(r.page.get_by_role("button", name="More actions").last), r.show(r.page.locator("button[name=action-publish]")))


async def v02_create_a_page(r):
    p = r.page
    await r.card("Create a page", "With a photo and some text, and a place in the menu", "How to create a new page.")
    await r.say("Open Pages, then Home. This list is the whole website.", r.goto("/admin/"), r.show(menu(r, "Pages")), r.goto("/admin/pages/3/"))
    await r.say("Click the plus sign beside Home to add a page underneath it.", r.go(p.get_by_role("link", name="Add child page").first))
    await r.say("Type a title, then a sentence or two that sums the page up.", r.write(p.locator("#id_title"), "Choir"),
                r.write(p.locator("#id_summary"), "We sing together before Christmas and Easter. Everyone is welcome."))
    await r.say("For the main photo, click Choose an image, then Upload. Give it a title that describes the picture.",
                pick_photo(r, p.get_by_role("button", name="Choose an image").first, "choir-evening", "Choir singing at the Christmas service"))
    await r.say("Photos must be under five megabytes, and saved as JPEG or PNG. Then press Upload.", finish_photo(r))
    await r.say("The body is built from blocks. Click the plus sign, and choose Text.", add_block(r, "Text"))
    await r.say("Then just type.", r.write(p.locator(".public-DraftEditor-content").first, "Rehearsals are on Thursdays at 18:30. No audition, just come along."))
    await r.say("Your work is saved as a draft as you go. To publish, click the small arrow, then Publish.", publish(r))
    await r.say("Here is the finished page. But visitors can't find it yet, because it isn't in any menu.", r.goto("/choir/"))
    await r.say("Open Settings, then Menus. Under Join in, add a block and choose your new page.", r.goto("/admin/settings/church/menusettings/"), r.show(p.locator("button.c-sf-add-button").first))
    await r.say("Search for the page, pick it, then save. Now it appears in the menu.", r.click(p.locator("button.c-sf-add-button").first), r.click(p.get_by_role("button", name="Choose a page").first),
                r.write(p.locator(".modal-content input[name=q]"), "Choir"), p.wait_for_timeout(900),
                r.click(p.locator(".modal-content").get_by_role("link", name="Choir", exact=True).first), r.go(p.get_by_role("button", name="Save", exact=True)),
                r.goto("/"), r.show(p.locator("footer").get_by_role("link", name="Choir")))


async def v03_upload_photos(r):
    p = r.page
    await r.card("Upload photos", "Add photos once, use them anywhere", "How to upload photos.")
    await r.say("Open Images. Every photo on the website is kept here.", r.goto("/admin/images/"))
    await r.say("Click Add an image. You can choose several photos at once.", r.go(p.get_by_role("link", name="Add an image").first))
    files = [PHOTOS / "young-adults-evening.jpg", PHOTOS / "games-night.jpg"]
    await r.say("They must be JPEG, PNG or WebP, and under five megabytes each. Many phone photos are bigger, so make them smaller first.", r.show(p.locator("form").filter(has=p.locator("input[type=file]")).first))
    await r.say("Each photo uploads by itself.", p.locator("input[type=file]").first.set_input_files(files), p.locator("#upload-list form").nth(1).wait_for())
    title = p.locator("#upload-list form").first.locator("[name$=title]")
    await r.say("Replace the file name with a title that says what the photo shows, so others can find it. Then click Update.", r.put(title, "Young adults Christmas evening"), r.click(p.locator("#upload-list form").first.get_by_role("button", name="Update")))
    await r.say("Now search for it here, or choose it from any page, article or newsletter.", r.goto("/admin/images/?q=young+adults+christmas"))
    await r.say("Only upload photos of people who are happy to be on a public website. Ask parents before you use pictures of children.")


async def v04_write_an_article(r):
    p = r.page
    await r.card("Write an article", "A blog post for the website and the app", "How to write a blog post.")
    await r.say("Open Articles and newsletters, then click New article.", r.goto("/admin/reading/"), r.go(p.get_by_role("link", name="New article")))
    await r.say("Add a title and the author's name. The date is already filled in.", r.write(p.locator("#id_title"), "Finding a table to sit at"), r.write(p.locator("#id_author"), "Sample Author"))
    await r.say("The excerpt is the short introduction people see in the list.", r.write(p.locator("#id_excerpt"), "What a pot of soup taught me about making room for others."))
    await r.say("Now add the article itself. Click the plus sign, choose Text, and write.", add_block(r, "Text"),
                r.write(p.locator(".public-DraftEditor-content").last, "I came to Brno with one suitcase and no plans for Saturday."))
    await r.say("Select some words to make them bold, or to turn them into a link.", p.keyboard.press("Shift+Home"))
    await r.say("Check how it looks on a phone, with the preview button at the top.", r.click(p.get_by_role("button", name="Toggle preview").first), p.wait_for_timeout(1500))
    await r.say("When you are happy, click the small arrow, then Publish.", r.click(p.get_by_role("button", name="Toggle preview").first), publish(r))
    await r.say("It's now on the website, under Going deeper.", r.goto("/thoughts/"))
    await r.say("And in the app, under Read. Publishing does not send anyone a message.", r.goto("/app/read/"))


async def v05_friday_newsletter(r):
    p = r.page
    await r.card("Send the Friday newsletter", "Publish it, then tell people", "How to publish the Friday newsletter, and let people know.")
    await r.say("Open Articles and newsletters, and click New Friday newsletter.", r.goto("/admin/reading/"), r.go(p.get_by_role("link", name="New Friday newsletter")))
    await r.say("Add a title, your name, and a short introduction. The introduction is also used in the message people receive.", r.write(p.locator("#id_title"), "Soup, songs and a new study"),
                r.write(p.locator("#id_author"), "BICF team"), r.write(p.locator("#id_excerpt"), "Join us for a winter soup lunch, and meet the new Tuesday group."))
    await r.say("Write the newsletter in a Text block.", add_block(r, "Text"), r.write(p.locator(".public-DraftEditor-content").last, "Bring a soup, or simply bring yourself. All are welcome."))
    await r.say("To let readers sign up straight from the newsletter, add a Sign-up sheet block, and pick the sheet.", add_block(r, "Sign-up sheet", 1), r.page.locator("select[id$=signup]").last.select_option(label=f"Winter soup lunch ({DAY:%d %b %Y})"))
    await r.say("Click the small arrow, then Publish. Now it's in the app and on record, but nobody has been told.", publish(r))
    await r.say("Telling people is a second step, and today only an administrator can do it. They will see an Announce link beside your newsletter.",
                p.context.clear_cookies(), r.login("owner"), r.goto("/admin/reading/"), r.show(p.get_by_role("link", name="Announce").first))
    await r.say("Announce fills in the message for you. Read it carefully, because it can't be edited or unsent afterwards.", r.go(p.get_by_role("link", name="Announce").first))
    await r.say("Tick the phone notification, tick email subscribers, or both. Then tick the box to confirm.", r.click(p.locator("#id_alert")), r.click(p.locator("#id_email")), r.click(p.locator("#id_confirm")))
    await r.say("Save sends it immediately. The Delivery columns show how many phones and emails accepted it.", r.go(p.locator("[name=_save]")), p.wait_for_timeout(900), r.goto("/staff/bulletin/announcement/"))
    await r.say("On the test site, real newsletter email only goes to the site owner. Everyone else is simulated.")


async def v06_signup_sheet(r):
    p = r.page
    await r.card("Create a signup sheet", "For a meal, a rota or an outing", "How to create a signup sheet.")
    await r.say("Open Signup sheets, and click New signup sheet.", r.goto("/admin/signup-sheets/"), r.go(p.get_by_role("link", name="New signup sheet")))
    await r.say("Give it a title. The box called Slug is the web address. It fills itself in, so leave it alone.", r.write(p.locator("[name=title]"), "Winter soup lunch"), r.show(p.locator("[name=slug]")))
    await r.say("You can skip these three tick boxes for a normal event.", r.show(p.locator("[name=standalone]").locator("..")))
    await r.say("Under Privacy, finish the sentence: we use your answers to plan the lunch. People see this when they sign up.", r.write(p.locator("[name=privacy_purpose]"), "to plan the lunch"))
    await r.say("Fill in the start, the end and the place. Times are always Brno time.", r.put(p.locator("[name=starts_at]"), f"{DAY}T12:30"), r.put(p.locator("[name=ends_at]"), f"{DAY}T14:30"), r.write(p.locator("[name=location]"), "Maják Center"))
    await r.say("Add a short welcome that people will read above the form.", r.write(p.locator("[name=intro]"), "Bring something warm to share."))
    await r.say("Slots are the choices people pick from. Each one needs a name, and the number of places.", r.write(p.locator("[name=slots-0-label]"), "Bring a soup"), r.put(p.locator("[name=slots-0-capacity]"), "3"))
    add = lambda name: p.locator(f"[data-formset={name}] [data-add-row]")
    await r.say("Click Add a slot for each extra choice. When one is full, new people join a waiting list automatically.", r.click(add("slots")), r.write(p.locator("[name=slots-1-label]"), "Bring bread or dessert"), r.put(p.locator("[name=slots-1-capacity]"), "4"))
    await r.say("Name, email and phone are already asked. Add a question only if you really need the answer. Never ask about health or faith.", r.click(add("questions")), r.write(p.locator("[name=questions-0-label]"), "What will you bring?"))
    await r.say("Click Save and publish.", r.go(p.get_by_role("button", name="Save and publish")))
    await r.say("Use the Public page link to see it as visitors do, and to copy the address to share.", r.show(p.get_by_role("link", name="Public page")), r.goto("/signup/winter-soup-lunch/"))
    await r.say("One more thing. A sheet by itself does not appear on the website's home page. The next video shows how to add the event.")


async def v07_event_on_the_calendar(r):
    p = r.page
    await r.card("Put an event on the calendar", "On the website, and in the app", "How to put an event on the calendar.")
    await r.say("Events live inside a page called This week. Open Pages, then Home, then This week.", r.goto("/admin/pages/3/"), r.show(p.get_by_role("link", name="This week").first), r.goto("/admin/pages/16/"))
    await r.say("Click the plus sign beside the title.", r.go(p.get_by_role("link", name="Add child page").first))
    await r.say("Add the title.", r.write(p.locator("#id_title"), "Winter soup lunch"))
    await r.say("Pick the date from the pop-up calendar. Don't type it. Typing it the usual way can quietly save today's date instead.", pick_date(r, p.locator("#id_date"), DAY))
    await r.say("Type the time as hours and minutes, for example 12:30, and add the place.", p.keyboard.press("Escape"), r.write(p.locator("#id_time"), "12:30"), r.write(p.locator("#id_location"), "Maják Center"))
    await r.say("Add one or two sentences about it.", r.write(p.locator("#id_summary"), "Warm soup, fresh bread and good company after a cold week."))
    await r.say("Under Sign-up sheet, choose the sheet you made. This joins the two together.", r.move(p.locator("#id_signup_slug"), True), p.locator("#id_signup_slug").select_option("winter-soup-lunch"))
    await r.say("Then click the small arrow, and Publish.", publish(r))
    await r.say("It's now on the website's home page, with a Sign up button.", r.goto("/"), p.get_by_text("Winter soup lunch").first.scroll_into_view_if_needed(), p.wait_for_timeout(400))
    await r.say("And in the app, on the home screen and in the calendar.", r.goto(f"/app/calendar/?month={DAY:%Y-%m}"), p.get_by_text("Winter soup lunch").first.scroll_into_view_if_needed(), p.wait_for_timeout(400))
    await r.say("Remember, the event page and the signup sheet each have their own date. If the plan changes, you must change both.")


async def v08_who_signed_up(r):
    p = r.page
    await r.card("See who has signed up", "For event organizers", "How to see who has signed up.")
    await r.say("Sign in with an organizer account. You go straight to the list of events.", r.goto("/organizer/events/"))
    await r.say("Choose an event to open it.", r.go(p.get_by_role("link", name="Winter soup lunch").first))
    await r.say("The first table shows each choice, how many places are taken, and how many people are waiting.", r.show(p.locator("table").first))
    await r.say("Below it is everyone who signed up, with their answers.", r.show(p.locator("table").nth(1)))
    await r.say("Use this list to show only confirmed people, or only the waiting list.", p.locator("[name=status]").select_option("waitlisted"), r.go(p.get_by_role("button", name="Filter")))
    await r.say("When someone cancels, the next person waiting is offered the place. They have twenty four hours to accept.", r.show(p.locator("table").nth(1)))
    await r.say("To print a list, download it for Excel. Keep the file private, and delete it after the event.", r.goto("/organizer/events/winter-soup-lunch/"), r.show(p.get_by_role("link", name="Excel")))
    await r.say("Everyone with a confirmed place is sent a reminder in the last two days before the event. You don't need to set that up.")


async def v09_phone_notification(r):
    p = r.page
    await r.card("Send a phone notification", "For administrators", "How to send a phone notification.")
    await r.say("Phone alerts are on a separate administrator screen. Go to the website address, followed by slash staff.", r.goto("/staff/"), r.show(p.get_by_role("link", name="Publish an announcement or send a phone alert")))
    await r.say("Click Publish an announcement.", r.go(p.get_by_role("link", name="Publish an announcement or send a phone alert")))
    await r.say("Keep the title short. It appears on people's locked screens, so never include private details.", r.write(p.locator("#id_title"), "Soup lunch this Saturday"), r.write(p.locator("#id_message"), "There is still room at the table. Bring a soup, or just come hungry."))
    await r.say("Choose the event, so that tapping through leads to the signup sheet.", r.move(p.locator("#id_event"), True), p.locator("#id_event").select_option(label="Winter soup lunch"))
    await r.say("Tick the phone notification. The number shows how many phones will receive it.", r.click(p.locator("#id_alert")))
    await r.say("Tick the last box to confirm, then Save. It goes out straight away.", r.click(p.locator("#id_confirm")), r.go(p.locator("[name=_save]")))
    await r.say("There is no undo, and no way to choose a later time. To send something on Friday morning, you have to press Save on Friday morning.", r.goto("/staff/bulletin/announcement/"))
    await r.say("The message also stays in the app, under Updates.", r.goto("/app/updates/"), p.get_by_text("Soup lunch this Saturday").first.scroll_into_view_if_needed(), p.wait_for_timeout(400))
    await r.say("Reminders to people who signed up are separate. They are sent by email, automatically.")


async def v10_repeat_move_cancel(r):
    p = r.page
    await r.card("Repeat, move or cancel", "Next month's sheet, and a change of plan", "How to repeat, move, or cancel an event.")
    await r.say("Events can't repeat by themselves yet. For next month, open Signup sheets and click Duplicate.", r.goto("/admin/signup-sheets/"), r.go(p.locator("tr", has_text="Winter soup lunch").get_by_role("link", name="Duplicate")))
    await r.say("Change the title, the web address and the date. The choices and questions are copied, but the people are not.", r.put(p.locator("[name=title]"), "February soup lunch"), r.put(p.locator("[name=slug]"), "february-soup-lunch"), r.put(p.locator("[name=starts_at]"), f"{NEXT}T12:30"))
    await r.say("Create the copy, check it, then Save and publish.", r.go(p.get_by_role("button", name="Create copy")), r.show(p.get_by_role("button", name="Save and publish")))
    await r.say("To move an event, open its signup sheet and change the date.", r.goto("/admin/signup-sheets/"), r.go(p.get_by_role("link", name="Winter soup lunch", exact=True).first), r.put(p.locator("[name=starts_at]"), f"{DAY}T13:00"))
    await r.say("When you save, everyone who signed up is emailed about the change, straight away.", r.go(p.get_by_role("button", name="Save changes")), r.show(p.locator(".messages").first))
    await r.say("Important. The event page still shows the old time. Open it under This week, change it there too, and publish.", r.goto("/admin/pages/16/"), r.go(p.get_by_role("link", name="Winter soup lunch").first), r.put(p.locator("#id_time"), "13:00"), publish(r))
    await r.say("To cancel, open the sheet, set Status to Canceled, and save. Everyone who signed up is told.", r.goto("/admin/signup-sheets/"), r.go(p.get_by_role("link", name="Winter soup lunch", exact=True).first), r.move(p.locator("[name=status]"), True), p.locator("[name=status]").select_option("canceled"), r.go(p.get_by_role("button", name="Save changes")))
    await r.say("Then unpublish the event page as well. If you forget, the website still says the event is on.", r.goto("/admin/pages/16/"), r.go(p.get_by_role("link", name="Winter soup lunch").first), r.click(p.get_by_role("button", name="More actions").last), r.show(p.get_by_role("link", name="Unpublish").or_(p.get_by_role("button", name="Unpublish")).last))


async def v11_using_the_app(r):
    p = r.page
    await r.card("Using the BICF app", "For everyone at church", "How to use the B I C F app.")
    await r.say("Open the website on your phone and tap Install app. The guide shows the steps for Android and iPhone.", r.goto("/install/"))
    await r.say("The home screen shows this Sunday, and what's coming up.", r.goto("/app/"), r.scroll(520))
    await r.say("Calendar shows the whole month.", r.goto(f"/app/calendar/?month={DAY:%Y-%m}"), r.scroll(420))
    await r.say("To get alerts, open Updates and tap Turn on notifications. Then tap Allow.", r.goto("/app/updates/"), r.show(p.locator("#notifications")))
    await r.say("To sign up for something, choose what you'd like to do.", r.goto("/signup/winter-soup-lunch/?app=1"), r.click(p.locator("label", has_text="Bring bread").first))
    await r.say("Fill in your name and email.", r.write(p.locator("[name=name]"), "Sample Visitor"), r.write(p.locator("[name=email]"), "visitor@example.test"))
    await r.say("Read how your details are used, tick the box, and tap Sign up.", r.click(p.locator("[name=consent]")), r.go(p.get_by_role("button", name="Sign up")))
    await r.say("You're in. This page is your receipt, and lets you cancel if plans change.", p.wait_for_timeout(300))


VIDEOS = {"01": ("01-find-your-way", v01_find_your_way, None, 0), "02": ("02-create-a-page", v02_create_a_page, "volunteer", 0),
          "03": ("03-upload-photos", v03_upload_photos, "volunteer", 0), "04": ("04-write-an-article", v04_write_an_article, "volunteer", 0),
          "05": ("05-friday-newsletter", v05_friday_newsletter, "volunteer", 1), "06": ("06-signup-sheet", v06_signup_sheet, "volunteer", 0),
          "07": ("07-event-on-the-calendar", v07_event_on_the_calendar, "volunteer", 1), "08": ("08-who-signed-up", v08_who_signed_up, "organizer", 2),
          "09": ("09-phone-notification", v09_phone_notification, "owner", 2), "10": ("10-repeat-move-cancel", v10_repeat_move_cancel, "volunteer", 2),
          "11": ("11-using-the-app", v11_using_the_app, None, 2)}


def lines(function):
    source = inspect.getsource(function)
    found = re.findall(r'r\.say\("((?:[^"\\]|\\.)*)"', source)
    return found + re.findall(r'r\.card\("[^"]*", "[^"]*", "([^"]*)"', source)


async def record(browser, device, key, voice):
    name, script, who, stage = VIDEOS[key]
    with Server(name, 8100 + int(key), WORK / f"stage{stage}.sqlite3") as server:
        phone = key == "11"
        context = await browser.new_context(**({**device, "viewport": {"width": 405, "height": 720}, "screen": {"width": 405, "height": 720}} if phone
                                                else {"viewport": {"width": W, "height": H}, "locale": "en-GB", "timezone_id": "Europe/Prague"}))
        await context.add_init_script(CURSOR)
        page = await context.new_page()
        r = Recorder(page, f"http://localhost:{server.port}", voice, phone)
        try:
            if who:
                await r.login(who)
            await r.begin()
            await script(r)
        except Exception as error:
            await page.screenshot(path=WORK / f"{name}-failed.png")
            print(f"{name}: FAILED {str(error)[:400]}", flush=True)
            return
        finally:
            await page.wait_for_timeout(100)
        await context.close()
    path, seconds = await asyncio.to_thread(r.save, name)
    print(f"{path.name}: {seconds:.0f}s, {path.stat().st_size / 1e6:.1f} MB", flush=True)
    for problem in r.problems:
        print(f"  CHECK {name}: the film differs from the screen by {problem}", flush=True)


async def main(keys):
    if not (WORK / "stage2.sqlite3").exists() or os.environ.get("BICF_FRESH"):
        prepare()
    voice = speak(sorted({line for key in keys for line in lines(VIDEOS[key][1])}))
    limit = asyncio.Semaphore(4)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("BICF_CHROMIUM"))
        async def one(key):
            async with limit:
                await record(browser, pw.devices["Pixel 7"], key, voice)
        await asyncio.gather(*map(one, keys))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or sorted(VIDEOS)))
