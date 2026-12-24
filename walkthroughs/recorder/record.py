"""Record the volunteer walkthroughs.

    .venv/Scripts/python walkthroughs/recorder/record.py            every video
    .venv/Scripts/python walkthroughs/recorder/record.py 05 07      only these

Everything happens on copies of db.sqlite3 with made-up people. The hosted site is never touched,
and film.py makes sure no email or phone alert can leave this computer.
"""
import asyncio, inspect, os, re, shutil, subprocess, sys
from datetime import date, timedelta

from playwright.async_api import async_playwright

from studio import CURSOR, FILM, H, PASSWORD, ROOT, W, WORK, Recorder, Server, speak

DAY = date.today() + timedelta(days=21)
DAY += timedelta(days=(5 - DAY.weekday()) % 7)  # a Saturday about three weeks away
SUNDAYS = [DAY + timedelta(days=1 + 7 * week) for week in range(3)]
LONG = f"{DAY:%A} {DAY.day} {DAY:%B}"
PHOTOS = WORK / "photos"

SEED = f'''
from base64 import urlsafe_b64encode
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo
from django.contrib.auth.models import Group, User
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from bulletin.models import Announcement, Device, EmailPreference
from church.models import EventPage, WeekPage
from events import services
from events.models import Event, FormField, Slot
stage = %d
for name, groups in (("volunteer", ["Editors"]), ("organizer", ["Editors", "Event organizers"])):
    user, _ = User.objects.get_or_create(username=name + "@example.test", defaults=dict(email=name + "@example.test"))
    user.set_password("{PASSWORD}"); user.is_active = True; user.is_staff = user.is_superuser = False; user.save()
    user.groups.set(Group.objects.filter(name__in=groups))
if not stage:
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    keys = dict(p256dh=urlsafe_b64encode(point).decode().rstrip("="), auth=urlsafe_b64encode(bytes(16)).decode().rstrip("="))
    Device.objects.bulk_create(Device(endpoint=f"https://fcm.googleapis.com/fcm/send/made-up-{{i}}", keys=keys) for i in range(34))
    EmailPreference.objects.bulk_create(EmailPreference(email=f"reader{{i}}@example.test", news=True, events=True, newsletters=True) for i in range(12))
    old = Announcement.objects.create(title="Carols tonight at 18:00", message="Doors open at 17:30. Bring a friend.", delivery="33 accepted, 0 failed, 1 expired")
    Announcement.objects.filter(pk=old.pk).update(published=datetime.now(ZoneInfo("Europe/Prague")) - timedelta(days=4))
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
        env = {**os.environ, **FILM, "DATABASE_URL": f"sqlite:///{(WORK / f'stage{stage}.sqlite3').as_posix()}", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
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


async def publish(r):
    await r.go(r.page.locator("button[name=action-publish]"))


def job(r, name):
    """A card on the start screen."""
    return r.page.locator(".desk-jobs a", has_text=name).first


async def look(r, text):
    """Bring something on the page into view without pointing at it."""
    await r.page.get_by_text(text).locator("visible=true").first.evaluate("e => e.scrollIntoView({block: 'center', behavior: 'instant'})")
    await r.page.wait_for_timeout(700)


# ---------------------------------------------------------------- the videos

async def v01_find_your_way(r):
    await r.card("Finding your way around", "Sign in, and where everything lives", "Finding your way around the website editor.")
    await r.say("Go to the website, scroll to the very bottom, and choose Volunteer sign in.", r.goto("/"), r.show(r.page.get_by_role("link", name="Volunteer sign in")))
    await r.say("Sign in with your own email and password. Please never share an account.", r.goto("/review/"),
                r.write(r.page.locator("[name=username]"), "volunteer@example.test"), r.write(r.page.locator("[name=password]"), PASSWORD))
    await r.say("This is the start screen. It asks what you would like to do.", r.go(r.page.get_by_role("button", name="Sign in")))
    await r.say("New event puts something on the website and in the app, with signups if you need them.", r.show(job(r, "New event")))
    await r.say("Here you write the Friday newsletter, or an article.", r.show(job(r, "Friday newsletter")), r.show(job(r, "New article")))
    await r.say("You can upload photos, see how many people have signed up, and send an alert to everyone's phone.", r.show(job(r, "Upload photos")), r.show(job(r, "See signups")), r.show(job(r, "Send an alert")))
    await r.say("Below that is everything coming up.", r.show(r.page.locator(".desk-table").first))
    await r.say("For anything else, use the menu on the left. Pages holds the rest of the website.", r.show(menu(r, "Pages")))
    await r.say("When you edit a page, Publish makes your change public straight away.", r.goto("/admin/pages/3/edit/"), r.show(r.page.locator("button[name=action-publish]")))
    await r.say("Save draft keeps your work, but visitors can't see it yet.", r.show(r.page.get_by_role("button", name="Save draft")))


async def v02_create_a_page(r):
    p = r.page
    await r.card("Create a page", "With a photo and some text, and a place in the menu", "How to create a new page.")
    await r.say("Open Pages, then Home. This list is the whole website.", r.goto("/admin/"), r.show(menu(r, "Pages")), r.goto("/admin/pages/3/"))
    await r.say("Click the plus sign beside Home to add a page underneath it.", r.go(p.get_by_role("link", name="Add child page").first))
    await r.say("Type a title, then a sentence or two that sums the page up.", r.write(p.locator("#id_title"), "Choir"),
                r.write(p.locator("#id_summary"), "We sing together before Christmas and Easter. Everyone is welcome."))
    await r.say("For the main photo, click Choose an image, then Upload. Give it a title that describes the picture.",
                pick_photo(r, p.get_by_role("button", name="Choose an image").first, "choir-evening", "Choir singing at the Christmas service"))
    await r.say("Photos straight from your phone are fine. The website makes them smaller for you.", finish_photo(r))
    await r.say("The body is built from blocks. Click the plus sign, and choose Text.", add_block(r, "Text"))
    await r.say("Then just type.", r.write(p.locator(".public-DraftEditor-content").first, "Rehearsals are on Thursdays at 18:30. No audition, just come along."))
    await r.say("When you are happy with it, click Publish. If you are not finished, choose Save draft instead.", publish(r))
    await r.say("Here is the finished page. But visitors can't find it yet, because it isn't in any menu.", r.goto("/choir/"))
    await r.say("Open Settings, then Menus. Under Join in, add a block and choose your new page.", r.goto("/admin/settings/church/menusettings/"), r.show(p.locator("button.c-sf-add-button").first))
    await r.say("Search for the page, pick it, then save. Now it appears in the menu.", r.click(p.locator("button.c-sf-add-button").first), r.click(p.get_by_role("button", name="Choose a page").first),
                r.write(p.locator(".modal-content input[name=q]"), "Choir"), p.wait_for_timeout(900),
                r.click(p.locator(".modal-content").get_by_role("link", name="Choir", exact=True).first), r.go(p.get_by_role("button", name="Save", exact=True)),
                r.goto("/"), r.show(p.locator("footer").get_by_role("link", name="Choir")))


async def v03_upload_photos(r):
    p = r.page
    await r.card("Upload photos", "Add photos once, use them anywhere", "How to upload photos.")
    await r.say("On the start screen, click Upload photos.", r.goto("/admin/"), r.show(job(r, "Upload photos")))
    files = [PHOTOS / "young-adults-evening.jpg", PHOTOS / "games-night.jpg"]
    await r.say("Choose your photos, or drag them here. You can add several at once.", r.go(job(r, "Upload photos")), r.show(p.locator("form").filter(has=p.locator("input[type=file]")).first))
    await r.say("Photos straight from an iPhone or Android phone work. They are made smaller, and hidden details like the location are removed.", p.locator("input[type=file]").first.set_input_files(files), p.locator("#upload-list form").nth(1).wait_for())
    first = p.locator("#upload-list form").first
    await r.say("Give each photo a title, so others can find it, and a short description for people who can't see it. Then click Update.", r.put(first.locator("[name$=title]"), "Young adults Christmas evening"), r.put(first.locator("[name$=description]"), "Young adults sharing a meal around a Christmas tree"), r.click(first.get_by_role("button", name="Update")))
    await r.say("Every photo is kept under Images. Search for it there, or choose it from any page, event or newsletter.", r.goto("/admin/images/?q=young+adults+christmas"), r.show(menu(r, "Images")))
    await r.say("Only upload photos of people who are happy to be on a public website. Ask parents before you use pictures of children.")


async def v04_write_an_article(r):
    p = r.page
    await r.card("Write an article", "A blog post for the website and the app", "How to write a blog post.")
    await r.say("On the start screen, click New article.", r.goto("/admin/"), r.show(job(r, "New article")))
    await r.say("Add a title and the author's name. The date is already filled in.", r.go(job(r, "New article")), r.write(p.locator("#id_title"), "Finding a table to sit at"), r.write(p.locator("#id_author"), "Sample Author"))
    await r.say("The excerpt is the short introduction people see in the list.", r.write(p.locator("#id_excerpt"), "What a pot of soup taught me about making room for others."))
    await r.say("Now add the article itself. Click the plus sign, choose Text, and write.", add_block(r, "Text"),
                r.write(p.locator(".public-DraftEditor-content").last, "I came to Brno with one suitcase and no plans for Saturday."))
    await r.say("Select some words to make them bold, or to turn them into a link.", p.keyboard.press("Shift+Home"))
    await r.say("Check how it looks on a phone, with the preview button at the top.", r.click(p.get_by_role("button", name="Toggle preview").first), p.wait_for_timeout(2500))
    await r.say("When you are happy, click Publish.", r.click(p.get_by_role("button", name="Toggle preview").first), publish(r))
    await r.say("It's now on the website, under Going deeper.", r.goto("/thoughts/"), look(r, "Finding a table to sit at"))
    await r.say("And in the app, under Read. Publishing does not send anyone a message.", r.goto("/app/read/"))


async def v05_friday_newsletter(r):
    p = r.page
    await r.card("Send the Friday newsletter", "Publish it, then tell people", "How to publish the Friday newsletter, and let people know.")
    await r.say("On the start screen, click Friday newsletter.", r.goto("/admin/"), r.show(job(r, "Friday newsletter")))
    await r.say("Add a title, the author, and a short introduction. The introduction is also used in the message people receive.", r.go(job(r, "Friday newsletter")), r.write(p.locator("#id_title"), "Soup, songs and a new study"),
                r.write(p.locator("#id_author"), "BICF team"), r.write(p.locator("#id_excerpt"), "Join us for a winter soup lunch, and meet the new Tuesday group."))
    await r.say("Write the newsletter in a Text block.", add_block(r, "Text"), r.write(p.locator(".public-DraftEditor-content").last, "Bring a soup, or simply bring yourself. All are welcome."))
    await r.say("To let readers sign up straight from the newsletter, add a Sign-up sheet block, and pick the sheet.", add_block(r, "Sign-up sheet", 1), r.show(p.locator("select[id$=signup]").last), p.locator("select[id$=signup]").last.select_option(label=f"Winter soup lunch ({DAY:%d %b %Y})"))
    await r.say("Click Publish. Now it's on the website and in the app, but nobody has been told.", publish(r))
    send = p.locator("tr", has_text="Soup, songs and a new study").get_by_role("link", name="Send an alert")
    await r.say("Telling people is a second step. Click Send an alert, beside your newsletter.", r.show(send))
    await r.say("The title, the message and the link are filled in for you. Read them carefully.", r.go(send), r.show(p.locator("[name=title]")), r.show(p.locator("[name=message]")))
    await r.say("Leave Right now selected, or choose a date and time instead.", r.show(p.locator(".desk-when")))
    await r.say("It shows on phones. Tick this box to email it as well. The numbers tell you how many people will get it.", r.show(p.locator("label", has_text="Show it on phones")), r.click(p.locator("[name=email]")))
    await r.say("Then click Send now. An alert can't be taken back, so check it first.", r.go(p.locator(".sheet-actions button[type=submit]")))
    await r.say("Here you can see how many phones and email addresses it reached.", p.wait_for_timeout(700), r.goto("/admin/alerts/"), r.show(p.locator("section", has_text="Sent").last.locator("tbody tr").first))


async def v06_create_an_event(r):
    p = r.page
    await r.card("Create an event", "On the website and in the app, with signups", "How to create an event.")
    await r.say("On the start screen, click New event.", r.goto("/admin/"), r.show(job(r, "New event")))
    await r.say("Say what it is called.", r.go(job(r, "New event")), r.write(p.locator("[name=title]"), "Winter soup lunch"))
    await r.say("Add the date, and the start and end times. Times are always Brno time.", r.put(p.locator("[name=date]"), str(DAY)), r.put(p.locator("[name=start]"), "12:30"), r.put(p.locator("[name=end]"), "14:30"))
    await r.say("Check the place, and describe it in a sentence or two. More details and a photo are optional.", r.show(p.locator("[name=location]")), r.write(p.locator("[name=summary]"), "Warm soup, fresh bread and good company after a cold week."))
    await r.say("If people should sign up, tick this box.", r.click(p.locator("[name=signup]")))
    await r.say("Add a line for each thing people can choose, with the number of places.", r.put(p.locator("[name=choices-0-label]"), "Bring a soup"), r.put(p.locator("[name=choices-0-capacity]"), "6"),
                r.click(p.locator("[data-formset=choices] [data-add-row]")), r.write(p.locator("[name=choices-1-label]"), "Just come and eat"), r.put(p.locator("[name=choices-1-capacity]"), "40"))
    await r.say("When a line is full, the next people join a waiting list. You don't need to do anything.")
    await r.say("Tick the reminder, and everyone with the app gets an alert at six in the evening the day before.", r.click(p.locator("[name=remind]")))
    await r.say("Then click Publish.", r.go(p.get_by_role("button", name="Publish", exact=True)))
    await r.say("Your event is in the list, with the number of places taken, and the time of the next alert.", r.show(p.locator("tr", has_text="Winter soup lunch").first))
    await r.say("It's on the website's home page, with a sign up button.", r.goto("/"), look(r, "Winter soup lunch"))
    await r.say("It's in the app's calendar too, where people can sign up on their phone.", r.goto(f"/app/calendar/?month={DAY:%Y-%m}"), look(r, "Winter soup lunch"))
    await r.say("Need another question on the signup form? Open the event, and click Signup questions and options.", r.goto("/admin/events/"), r.go(p.get_by_role("link", name="Winter soup lunch", exact=True).first), r.show(p.get_by_role("link", name="Signup questions and options")))


async def v07_rota_or_form(r):
    p = r.page
    await r.card("Make a rota or a form", "For signups that aren't an event", "How to make a rota, or a signup form.")
    await r.say("Use this for things that don't belong in the calendar, like a welcome team rota. Open Signup sheets.", r.goto("/admin/"), r.click(menu(r, "Signup sheets")), p.wait_for_load_state())
    await r.say("Click New signup sheet. Or save time, and choose Duplicate beside an old one.", r.go(p.get_by_role("link", name="New signup sheet")))
    await r.say("Say what it is for.", r.write(p.locator("[name=title]"), "Sunday welcome team"))
    await r.say("Tick this box, because it's a rota and not an event. Then choose how long people can fill it in.", r.click(p.locator("[name=standalone]")), r.put(p.locator("[name=starts_at]"), f"{SUNDAYS[-1]}T09:00"))
    await r.say("Add the place, and a message for people to read above the form.", r.write(p.locator("[name=location]"), "Maják Center"), r.write(p.locator("[name=intro]"), "Come at 9:30 and greet people at the door."))
    names = [f"{day:%A} {day.day} {day:%B}" for day in SUNDAYS]
    add = lambda name: p.locator(f"[data-formset={name}] [data-add-row]")
    await r.say("Now add the choices. For a rota, use one line for each date, with the number of people you need.", r.write(p.locator("[name=slots-0-label]"), names[0]), r.put(p.locator("[name=slots-0-capacity]"), "2"),
                r.click(add("slots")), r.write(p.locator("[name=slots-1-label]"), names[1]), r.put(p.locator("[name=slots-1-capacity]"), "2"))
    await r.say("Name, email and phone are already asked. Add a question only if you really need the answer.", r.click(add("questions")), r.write(p.locator("[name=questions-0-label]"), "Which languages do you speak?"))
    await r.say("Then finish the sentence that tells people why you ask.", r.put(p.locator("[name=privacy_purpose]"), "to plan the welcome team"))
    await r.say("Click Publish.", r.go(p.get_by_role("button", name="Publish", exact=True)))
    await r.say("Public page shows it as visitors see it.", r.go(p.get_by_role("link", name="Public page").first))
    await r.say("Copy its address to share it. You can also add it to any page or newsletter, with a Sign-up sheet block.", r.scroll(260))


async def v08_who_signed_up(r):
    p = r.page
    await r.card("See who has signed up", "For event organizers", "How to see who has signed up.")
    await r.say("On the start screen, click See signups.", r.goto("/admin/"), r.show(job(r, "See signups")))
    row = p.locator("tr", has_text="Winter soup lunch").first
    await r.say("Everyone who can edit events sees how many places are taken.", r.go(job(r, "See signups")), r.show(row))
    await r.say("Names are private. If you are an event organizer, you also see this link. Click See who.", r.go(row.get_by_role("link", name="See who")))
    await r.say("The first table shows each choice, how many places are left, and how many people are waiting.", r.show(p.locator("table").first))
    await r.say("Below it is everyone who signed up, with their answers.", r.show(p.locator("table").nth(1)))
    await r.say("Use this list to show only confirmed people, or only the waiting list.", p.locator("[name=status]").select_option("waitlisted"), r.go(p.get_by_role("button", name="Filter")))
    await r.say("When someone cancels, the next person waiting is offered the place by email. They have twenty four hours to accept.", r.show(p.locator("table").nth(1)))
    await r.say("To print a list, download it for Excel. Keep the file private, and delete it after the event.", p.locator("[name=status]").select_option(""), r.go(p.get_by_role("button", name="Filter")), r.show(p.get_by_role("link", name="Excel")))
    await r.say("Everyone with a confirmed place gets a reminder email before the event. You don't need to set that up.")


async def v09_send_an_alert(r):
    p = r.page
    submit = p.locator(".sheet-actions button[type=submit]")
    await r.card("Send or schedule an alert", "To everyone's phone, now or later", "How to send an alert to everyone's phone.")
    await r.say("On the start screen, click Send an alert.", r.goto("/admin/"), r.show(job(r, "Send an alert")))
    await r.say("Keep the title short. It appears on locked screens, so never include anything private.", r.go(job(r, "Send an alert")), r.write(p.locator("[name=title]"), "Soup lunch on Saturday"))
    await r.say("Choose the event under Link to. You can leave the message empty, and we write the day, time and place for you.", r.show(p.locator("[name=message]")), r.move(p.locator("[name=link]"), True), p.locator("[name=link]").select_option(label=f"Winter soup lunch ({DAY:%a} {DAY.day} {DAY:%b})"))
    await r.say("Now choose when. Right now sends it immediately, and it can't be taken back.", r.show(p.locator(".desk-when label", has_text="Right now")))
    await r.say("Or tie it to the event. For example, two days before, at ten in the morning. If the event moves, the alert moves too.", r.click(p.locator("[name=when][value=before]")), p.locator("[name=days_before]").select_option("2"), r.put(p.locator("[name=before_time]"), "10:00"))
    await r.say("This number is how many phones have alerts turned on. You can email it as well.", r.show(p.locator("label", has_text="Show it on phones")), r.show(p.locator("label", has_text="Also email it")))
    await r.say("Click Schedule.", r.go(submit))
    await r.say("Everything that is coming up is listed here. You can edit it, pause it, or delete it until it goes out.", r.show(p.locator("tr", has_text="Soup lunch on Saturday").first))
    await r.say("For something regular, choose a date and time, and then Repeat. This one goes out every Friday at six.", r.goto("/admin/alerts/add/"), r.write(p.locator("[name=title]"), "See you on Sunday at 10:30"), r.write(p.locator("[name=message]"), "Coffee is ready from ten. Bring a friend."),
                r.click(p.locator("[name=when][value=at]")), r.put(p.locator("[name=date]"), str(DAY - timedelta(days=8))), r.put(p.locator("[name=time]"), "18:00"), r.move(p.locator("[name=repeat]"), True), p.locator("[name=repeat]").select_option("week"))
    await r.say("Click Schedule again.", r.go(submit))
    await r.say("Further down are the alerts already sent, and how many phones accepted each one.", r.show(p.locator("section", has_text="Carols tonight").locator("tbody tr").first))
    await r.say("Every alert that was sent also stays in the app, under Updates.", r.goto("/app/updates/"), look(r, "Carols tonight"))


async def v10_move_or_cancel(r):
    p = r.page
    event = lambda: p.get_by_role("link", name="Winter soup lunch", exact=True).first
    await r.card("Move or cancel an event", "Change it once, and everyone is told", "How to move, or cancel, an event.")
    await r.say("Open Events, and click the event.", r.goto("/admin/events/"), r.go(event()))
    await r.say("To move it, change the date or the time.", r.put(p.locator("[name=start]"), "13:00"), r.put(p.locator("[name=end]"), "15:00"))
    await r.say("Then click Save changes.", r.go(p.get_by_role("button", name="Save changes")))
    await r.say("The website, the app and the signup form all change together. Everyone who signed up is emailed the new time.", r.show(p.locator(".messages").first))
    await r.say("To cancel, open the event again, and click Cancel this event.", r.go(event()), r.go(p.get_by_role("link", name="Cancel this event")))
    await r.say("This page tells you what will happen, and how many people will be emailed.", r.show(p.locator("strong", has_text="emailed").first))
    await r.say("Click Yes, cancel the event.", r.go(p.get_by_role("button", name="Yes, cancel the event")))
    await r.say("The event stays on the website, clearly marked as canceled, so nobody turns up by mistake.", r.goto("/week/winter-soup-lunch/"))
    await r.say("Phones don't buzz by themselves. If people may already be on their way, send an alert as well.", r.goto("/admin/"), r.show(job(r, "Send an alert")))
    await r.say("Changed your mind? Open the event, and choose Put it back on.", r.goto("/admin/events/"), r.go(event()), r.show(p.get_by_role("link", name="Put it back on")))


async def v11_using_the_app(r):
    p = r.page
    await r.card("Using the BICF app", "For everyone at church", "How to use the BICF app.")
    await r.say("Open the website on your phone and tap Install app. The guide shows the steps for Android and iPhone.", r.goto("/install/"))
    await r.say("The home screen shows this Sunday, and what's coming up.", r.goto("/app/"), r.scroll(520))
    await r.say("Calendar shows the whole month.", r.goto(f"/app/calendar/?month={DAY:%Y-%m}"), r.scroll(420))
    await r.say("To get alerts, open Updates and tap Turn on notifications. Then tap Allow.", r.goto("/app/updates/"), r.show(p.locator("#notifications")))
    await r.say("Prefer email? Open My details, choose what you want, and tap the button. We send you a link to confirm.", r.goto("/app/details/"), p.locator("#email").scroll_into_view_if_needed(), r.write(p.locator("#email [name=email]"), "visitor@example.test"), r.click(p.locator("#email [name=events]")), r.show(p.locator("#email button")))
    await r.say("To sign up for something, choose what you'd like to do.", r.goto("/signup/winter-soup-lunch/?app=1"), r.click(p.locator("label", has_text="Bring bread").first))
    await r.say("Fill in your name and email.", r.write(p.locator("[name=name]"), "Sample Visitor"), r.write(p.locator("[name=email]"), "visitor@example.test"))
    await r.say("Read how your details are used, tick the box, and tap Sign up.", r.click(p.locator("[name=consent]")), r.go(p.get_by_role("button", name="Sign up")))
    await r.say("You're in. A confirmation email is on its way, with a link to cancel if your plans change.", p.wait_for_timeout(300))


VIDEOS = {"01": ("01-find-your-way", v01_find_your_way, None, 2), "02": ("02-create-a-page", v02_create_a_page, "volunteer", 0),
          "03": ("03-upload-photos", v03_upload_photos, "volunteer", 0), "04": ("04-write-an-article", v04_write_an_article, "volunteer", 0),
          "05": ("05-friday-newsletter", v05_friday_newsletter, "volunteer", 2), "06": ("06-create-an-event", v06_create_an_event, "volunteer", 0),
          "07": ("07-rota-or-form", v07_rota_or_form, "volunteer", 0), "08": ("08-who-signed-up", v08_who_signed_up, "organizer", 2),
          "09": ("09-send-an-alert", v09_send_an_alert, "volunteer", 2), "10": ("10-move-or-cancel", v10_move_or_cancel, "volunteer", 2),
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
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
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
    limit = asyncio.Semaphore(3)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("BICF_CHROMIUM"))
        async def one(key):
            async with limit:
                await record(browser, pw.devices["Pixel 7"], key, voice)
        await asyncio.gather(*map(one, keys))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or sorted(VIDEOS)))
