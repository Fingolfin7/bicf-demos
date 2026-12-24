# BICF site and app review

Reviewed 24 December 2026 at commit `03c3e9a`. The findings below describe that version.

## Fixed since the review

These are changed in the code and covered by tests.

* **A1, A2, B2:** one New event form. The page follows its signup sheet, and a canceled event says so everywhere.
* **A5, A6:** a double tap shows the receipt, and the help text is visible.
* **B1, partly:** alerts and signup numbers are in the website editor. Sunday speakers and group signups are still under `/staff/`.
* **B3:** a start screen with a button for each common job.
* **C1:** signups get real email. So do people who ask for updates, volunteers who forgot their password, and the contact inbox team. The contact form is open.
* **C2:** alerts can be scheduled, repeated, paused and tied to an event.
* **C3, partly:** the site keeps its own time while awake, but on the free host it still needs a punctual outside timer to wake it.
* **D8:** the smoke test expects `/app/`.

* **A3:** dates use the browser's own date box. A date typed anywhere else that can't be read gives an error instead of saving today.
* **B4:** Publish is the main button, beside Save draft. The approval step that locked pages is gone.
* **B6:** photos can be up to 25 MB, including iPhone HEIC. The site shrinks them and removes the location stored in them.
* **B8:** the signup sheet form asks for title, date, place and choices first. The rest is under More options. It warns before unsaved work is lost, and each error links to its field.
* **Email updates in My details:** the box for the email address was only a few millimetres wide, so people couldn't see what they typed. Found while recording the videos.

Still open: A4, A7 in the signup sheet builder, B5, B7, B9, B10, C4, C5 and D1 to D7.

**In short:** the machinery works. Signups are stored, places are never oversold, the waiting list moves up, and push reaches a real phone. The trouble is in what volunteers see. Several ordinary actions go wrong silently, and an event lives in two places that can disagree. Fix group A before giving volunteers access.

How each finding was checked:

* **Live**: seen on bicf-staging.onrender.com
* **Local**: reproduced in a browser on a copy of the local database

## What was tested on the live site

| Step | Result |
| --- | --- |
| Create and publish a signup sheet | Works. It appears in the app at once, but **not on the website home page** (B2) |
| Add an event page and attach the sheet | Works. Shown on the home page, This week, app home and app calendar |
| Three people sign up for the last two places | Two confirmed, one put on the waiting list. All stored with their answers |
| Confirmation email | A **real email arrived** in the owner's Gmail within seconds, using the owner-only test. **Ordinary signups get no real email** (C1) |
| Cancel from the link in that email | Works. The cancellation email arrived too |
| Waiting list | The freed place was offered to the next person, who accepted it |
| Automatic reminder | Queued for all three confirmed people when the scheduled job was started by hand. Simulated, not delivered |
| Phone notification | Accepted for 1 of 1 devices. The owner confirmed it arrived on the phone |
| Move the event by editing the sheet | All three people were sent the new date. The **website and app kept the old one** (A2) |
| Cancel the event | All three people were told. The **website and app still advertised it** (A1) |

## A. Fix before volunteers use it

**A1. A canceled event still looks like it is on.** Live. After canceling the sheet, the website home, This week, app home and app calendar all still list the event. The website keeps its Sign up button. People will travel to something that isn't happening.
* Cause: `bulletin/views.py:31` drops the canceled sheet but keeps the page. `event_page.html:16`, `event_row.html:8` and `event_card.html:10` only check that a sheet address exists.
* Fix: look up the attached sheet whatever its status, show "Canceled", and hide the button.
* Evidence: [website](evidence/canceled-website.jpg), [app](evidence/canceled-app.jpg)

**A2. The event page and signup sheet hold separate dates.** Live. I moved the sheet to Sunday 27 December 14:00. Everyone signed up was told, but the website and app still said Saturday 26 December 10:00. Nothing warned me.
* Cause: `church/models.py` (`EventPage.date` and `time`) and `events/models.py` (`starts_at`) are never compared.
* Fix: when a sheet is attached, take the date, time and place from it. As a stopgap, warn on both screens when they differ.

**A3. Typing a date saves today's date instead.** Local. On an event page, typing `10.2.2027` or `10/02/2027` and pressing Tab changes the field to today, and it publishes without an error. Only `2027-02-10` works.
* Cause: Wagtail's default date format. There is no format in `bicf/settings.py` and no hint beside the field. Articles and newsletters use the same field.
* Fix: set `WAGTAIL_DATE_FORMAT` to `%d.%m.%Y`, accept that format as input, and add an example. Test it, because this fix is untried.
* Evidence: [event published on the wrong day](evidence/typed-date.jpg)

**A4. Rotas accept past dates and send the wrong date.** The live coffee rota still offers dates in November. On the local copy, booking 22 November works, and the receipt says Sunday 31 January. The calendar file and reminder use 31 January too.
* Cause: slots are plain text with no date (`events/models.py`, `Slot`).
* Fix: give each slot an optional date. Use it to close the slot, for the receipt, calendar file and reminder, and shift it when the sheet is duplicated.
* Evidence: [receipt](evidence/rota-past-date.jpg)

**A5. Double-tapping Sign up loses the receipt.** Local. The place is saved, but the person sees "No new place was reserved and no email was sent", with no cancel link.
* Cause: `events/views.py`, `signup`, treats the second tap as a stranger. The button is never disabled.
* Fix: if the submission key matches, show the receipt. Also disable the button after the first tap.
* Evidence: [what the visitor sees](evidence/double-tap.jpg)

**A6. Help text on the signup sheet screen is invisible.** Local, light mode. It is white on white, including "It cannot change once saved" and "Canceling queues a notice to everyone signed up".
* Cause: `static/pwa/builder.css:6` uses the dark sidebar's colour.
* Fix: one line. Use `var(--w-color-text-meta)`.
* Evidence: [blank gaps under the fields](evidence/invisible-help.jpg)

**A7. Two people editing one sheet overwrite each other.** Local. Both are told "Saved". The first person's change is gone, and sheets have no history.
* Cause: `events/builder.py`, `SheetFormSet.clean`, checks rows but not the sheet's own fields.
* Fix: refuse a stale save by comparing `updated_at`.

## B. Clunky for volunteers

**B1. There are three back offices, and volunteers are locked out of two.** The website editor is `/admin/`, attendee lists are `/organizer/events/`, and phone alerts, Sunday speakers and group signups are in the raw database screens at `/staff/`. A volunteer who creates a sheet cannot see who signed up: they get a bare "403 Forbidden". Announcements need a full superuser.
* Fix: move announcements, Sunday speakers and group signups into the website editor behind an "Announcer" role. Add a "See signups" link on each sheet, and let one person hold both roles.

**B2. Making one event takes two forms.** A sheet alone is missing from the website home page. A page alone has no signup. A draft sheet can't be attached, and nothing explains why.
* Fix: one "New event" form with a "People need to sign up" tick box.

**B3. The first screen is blank.** Volunteers land on a page count and a search box.
* Fix: add buttons for New event, Friday newsletter, New article, Upload photos, and See signups.

**B4. Publish is hidden.** The large button is "Save draft". Publish sits behind a small arrow, next to "Submit to Moderators approval", which locks the volunteer out of their own page. Nobody is in the Moderators group.
* Fix: set `WAGTAIL_WORKFLOW_ENABLED = False` and make Publish visible.

**B5. New pages can't be found.** "Show in menus" does nothing. The real control is Settings › Menus.
* Fix: remove that tick box and link to Menus after publishing.

**B6. Many phone photos are refused.** The limit is 5 MB, and iPhone HEIC photos aren't accepted. The message doesn't say what to do.
* Fix: accept larger files and HEIC, and shrink them on upload.

**B7. Organizers can only look.** They can't correct a detail, cancel someone, resend an email or add a walk-in. The screen tells them to retry failed emails in a place they can't open.
* Fix: add Edit, Cancel, Resend and Add person buttons.

**B8. The signup sheet form is long and technical.** Slug, Standalone, Reusable template and Restricted list come before the date. "The date above" actually refers to a date further down. Leaving the screen loses added slots without a warning, and on a phone the error can be far below the message.
* Fix: ask for title, date, place and choices first, and put the rest under "More options". Add a leave warning and link to each error.

**B9. Newsletters don't reach the website's list.** They appear in the app, but not under Going deeper.

**B10. Smaller things**
* Ticking "Reusable template" takes a live sheet offline.
* Un-canceling an event tells nobody.
* An all-day event closes for signups at midnight, before the day starts.
* The organizer list says "Simulated" even for the email that really was delivered.
* Same-day events sort as text, so 17:00 comes before 9:00.

## C. Missing, or not ready for launch

**C1. Real email for ordinary signups.** Deliberately off on staging, and right for now. It is the largest launch blocker, together with choosing hosting. See `BACKEND-TODO.md`.

**C2. Scheduled or recurring notifications do not exist.** An announcement goes out the moment it is saved. It can't be edited, scheduled or repeated. The only automatic message is one reminder email in the last 48 hours before an event. Nothing automatic goes to phones.
* Suggested first version: a "Send at" time, "Repeat weekly", and an optional phone reminder the day before an event.
* Do C3 first, or "Friday at 9:00" could arrive in the afternoon.

**C3. The hourly job is not hourly.** GitHub ran it 37 times in 10.7 days, where about 258 were expected. The usual gap is 6.4 hours, and the longest was 21.3 hours. Waiting-list offers last 24 hours, so expiry and reminders can be very late.
* Fix: use a dependable scheduler, and alert someone when a run is missed.

**C4. Events can't repeat.** Monthly events mean duplicating the sheet and creating a new page every time.

**C5. People can't find their own signups.** Lose the receipt and there is no way back. Receipt links stop working after 7 days.
* Fix: list bookings under My details, and offer "Email me my links".

## D. Visitor app and website

* **D1.** "Group details" goes to the home page for 5 of the 7 groups. Their page link is set to Home. (Live)
* **D2.** On This week, form deadlines look like event dates. "Request a welcome pack, Thursday 23 December" really closes in 2027. (Live)
* **D3.** Multi-day events only show on their first day in the app calendar. (Local)
* **D4.** Links such as Full details and Cancel drop app users into the website. (Local)
* **D5.** After a form error the page looks unchanged on a phone, because the message is off-screen. (Local)
* **D6.** Weekly groups are missing from the app calendar. (Local)
* **D7.** "Page not found" is unstyled and has no way back. (Live)
* **D8.** `scripts/check_preview.py:86` still expects the app to start at `/`, but it now starts at `/app/`, so the deployed smoke test should fail there. Found by reading the code, not by running it.

## Suggested order

1. **Quick fixes:** A6, B4, A3, A5, D1, D8.
2. **One source of truth for events:** A1, A2, then B2. Taking the date and status from the sheet fixes the first two.
3. **Volunteer home and roles:** B3, B1, B7.
4. **Dated rota slots:** A4.
5. **Dependable scheduler, then scheduled and repeating announcements:** C3, C2, C4.
6. **Real email and hosting:** C1, once leadership approves.

## Not tested

* Installing on an iPhone, or notifications on one.
* A genuine iPhone HEIC photo. A stand-in file was used.
* What tapping the notification opens on the phone.
* Newsletter email to subscribers. Nobody was opted in, so the test reported "No subscribers".
* The Django test suite was not rerun. It passed in GitHub CI on this same commit.
