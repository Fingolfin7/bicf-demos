# Brno International Christian Fellowship

See the [deferred backend work](BACKEND-TODO.md) for outstanding decisions, code references and acceptance checks.

Crossroads runs on Django 5.2, Wagtail 7.4 and TypeScript. The [staging website](https://bicf-staging.onrender.com/) and [mobile installation guide](https://bicf-staging.onrender.com/install/) are open to visitors. Staging is unindexed. Anyone with a link can see published pages and public photos. Keep personal contact details, private addresses and confidential information off published pages. "Staging" means only that it hasn't replaced the church's main site yet. Signups, email, phone alerts and the contact form are real, so test with real details. The prayer box stays closed until leadership decides who may read requests.

## Installed app

Open [the BICF app](https://bicf-staging.onrender.com/app/) or launch it from the home screen. Existing standalone installs starting at the website root redirect into the app. Regular browser visits to the root still show the website. My details stores optional autofill in local storage on this device. It fills blank name, email and phone fields and matching address, preferred name and T-shirt size questions on new signups. Try the sample welcome pack. Avoid shared devices. Clearing autofill leaves submitted bookings and email preferences alone.

Remember privacy notices is optional. This device remembers up to 20 fingerprints of terms and questions from successful signups. A matching form offers an explicit combined agreement and submit button. There is no automatic approval. Changed notices, different questions, restricted sheets and validation errors use the full notice and a fresh checkbox. The server verifies the signed notice for each submission.

* Home and Calendar combine published Wagtail listings, dated signup sheets and Sunday services in Prague time. In [Staff](https://bicf-staging.onrender.com/staff/) use Sundays for dated topics, speakers and notes. Group signups connect existing weekly groups to signup sheets. Unpublished, canceled, closed and template sheets cannot take new registrations. The preview migration adds two clearly labeled sample Sundays and two sample group interest sheets to the populated demo.
* In Updates, enable phone notifications on each device. On iOS, open the installed home-screen app first. Web Push uses a random VAPID key encrypted with the deployment secret in the database. Preserve both across deployments. Remove subscriptions from Updates. Expired endpoints are removed on provider responses of 404 or 410. No authenticated responses are stored by the worker.
* In My details, choose System, Light or Dark and choose email updates for church news, events and Friday newsletters. We email a link first. Nothing is stored about an address until its owner opens the link and confirms (`bulletin/mail.py`). Every update carries an unsubscribe link. Emails about a person's own signups are separate.
* In [Articles & newsletters](https://bicf-staging.onrender.com/admin/reading/), create an article or Friday issue. Add Text, Photo, Link preview, Button or Sign-up sheet blocks. Use a public link, description and optional photo for a preview card. Save a draft, check mobile preview and publish. Only explicitly published public posts appear in the app. The issue date orders the archive. Keep private newsletter details off public pages. The sample Friday issue is illustrative. No mailing list or mailbox is imported.
* Read shows posts by date and remembers the last 100 opened revisions locally. Home highlights use a photo from the website hero, the next event and the latest public newsletter and article. Swipe or use the arrow buttons. Edit YouTube, Instagram and Facebook in Settings → Church details for both website and app.
* Open [App highlights](https://bicf-staging.onrender.com/admin/app-highlights/) in Wagtail. In the App highlights tab, keep Automatic, choose cards manually, or hide the section. Add photos, public pages or signup sheets. Change covers and drag to reorder. Select App home in Preview. Review any other pending Home edits before publishing because the website and highlights share the Home revision. Editors can publish. Draft-only contributors need a publisher.
* Editors open [Alerts](https://bicf-staging.onrender.com/admin/alerts/) to send a phone alert now, at a chosen time, every week, every two weeks, every month, or some days before an event. Email subscribers can be included. Scheduled alerts can be edited, paused and deleted. A reminder moves with its event and isn't sent if the event is canceled. Each sent alert also appears in Home and Updates in the app. Use public text only. The rules are in `bulletin/alerts.py`.
* Alerts shows how many phones and inboxes accepted each message. Workers run after commit without durable retries, so a restart can interrupt a delivery. An alert more than three hours late is skipped, with a note saying so.

## Events, alerts and email

* The [start screen](https://bicf-staging.onrender.com/admin/) has a button for each common job. [Events](https://bicf-staging.onrender.com/admin/events/) lists every event with its number of signups. **New event** makes the page and the signup in one form. The signup sheet decides the date, time and place, and the page follows it. Canceling marks the event as canceled everywhere and emails the people who signed up. Editors see numbers. Only event organizers see names.
* Email goes through Brevo to the address each person gave. `BICF_LIVE_EMAIL=0` in Render stops all of it at once. `EVENTS_EMAIL_DAILY_LIMIT` (150) covers signups and updates together, because the Brevo account allows 300 a day and is shared. Updates always leave 30 emails for signups. One address gets at most 12 signup emails a day. Reserved test addresses such as `@example.test` never receive mail.
* The contact form stores each message under Inbox and emails the **Contact inbox** group a link, without the message. If nobody is in that group, site administrators get the link. Mark messages as answered at [Retention](https://bicf-staging.onrender.com/staff/retention/), which starts the 90-day deletion period.
* The prayer box works the same way with the **Prayer team** group. Nobody is in it yet, so site administrators get the link and read the requests. `BICF_PRAYER_FORM=0` closes the box.
* The free host sleeps when nobody visits, so something must wake it for alerts and reminders to be on time. While it is awake, `bulletin/ticker.py` sends alerts, email retries and waitlist deadlines on the minute and looks for anything else once an hour. The hourly GitHub workflow often runs late. A superuser can connect a punctual outside timer at [Alerts → Timer](https://bicf-staging.onrender.com/admin/alerts/timer/). A paid Render plan never sleeps and needs no outside timer. After upgrading, set `BICF_ALWAYS_ON=1` to hide the lateness warning.

## Access and editing

* Open **Volunteer sign in** in the footer and choose [Request access](https://bicf-staging.onrender.com/request-access/). Enter your email address and a unique password twice. The account stays inactive until approved. No email will arrive.
* An existing superuser opens [Account requests](https://bicf-staging.onrender.com/staff/staging/pendingrequest/), selects one request, chooses **Approve one as Editor** or **Approve one as Event organizer**, and clicks **Go**. Check the person's identity and request reference in person or through a phone number you already know. Approve only a matching request for the agreed role. Reject unrecognized requests. Tell the volunteer directly once approved.
* [Sign in](https://bicf-staging.onrender.com/review/) with your own email and password. Editors land in Wagtail and organizers land on their event dashboard. Neither role receives Django staff or superuser status. Administrators with an existing username can keep using it. The owner recovery script is only for the existing site owner. Never share passwords or place credentials in links or logs.
* **Editors** can publish pages, edit church details and menus, manage weekly groups and choose or upload photos. For draft-only work create a group with admin access and add/change page permissions but no publish permission.
* Try Pages → Home → Young adults → Edit. Add a Photo and Text, choose Upcoming events and a Sign-up sheet, then drag the sections or use the move controls. Check the phone preview, save a draft and publish. In History, select an older revision, review it and publish the restored version. Check navigation and links on the published page.
* Open [Signup sheets](https://bicf-staging.onrender.com/admin/signup-sheets/) in Wagtail as an editor. Create a sheet, duplicate an existing one or use a template. Choose a date in Prague time, add at least one active slot with its capacity, then add questions. Preview before publishing. Saved edits to a published sheet go live immediately. Use a draft copy to try changes privately.
* A sheet is stored as an Event record. It can stand alone with a closing deadline or describe an event with calendar links. Attach it using the Sign-up sheet block on any page. Add multiple blocks for distinct sheets at the same event. Each sheet has its own slots, registrations, capacities and exports. Keep the public address stable. Rename and reorder slots in place, and deactivate slots no longer offered.
* Photos can be up to 25 MB in JPEG, PNG, WebP, GIF or HEIC. `church/photos.py` shrinks them to 2000 pixels, turns HEIC into JPEG and drops hidden details such as location. It works on one photo at a time and refuses HEIC above 30 megapixels, because a larger one would nearly fill 512 MB of memory.
* Question IDs survive edits. Each registration stores a snapshot of the label, type and answer. Removing a question keeps existing answers in the organizer export. Avoid asking for sensitive information.
* Superusers can limit access to a sheet under [Staff → Events](https://bicf-staging.onrender.com/staff/events/event/) by selecting its organizers. With no assignments, ordinary sheets allow anyone with attendee permission. Sensitive sheets require an assignment as well as that permission, so only superusers can see their entries until organizers are assigned.
* **Event organizers** use `/organizer/events/` for totals, registrations, failed notices and CSV/XLSX exports. Staff with this group can retry failed notifications at `/staff/events/notification/`. Never store exports in Git. Remove group access or deactivate departing users. Editors do not automatically get organizer access.

Brevo receives each recipient's address and the content of their email. A name that looks like a link is left out of the greeting, so the form can't be used to send links to strangers.

### Private confirmation test

The owner can open [Test a confirmation email](https://bicf-staging.onrender.com/staff/test-email/) and choose an open sample option. This reserves one place under a random fictional address. The owner should cancel through the email to release it. Only this booking’s confirmation and cancellation go to a real inbox. Its other notices, including reminders, stay in sandbox mode.

Delivery requires the BICF staging hostname and a private `BICF_TEST_RECIPIENT` setting that matches both the verified Brevo sender and an active superuser. Removing that setting disables delivery. The page accepts no recipient field. No change to the shared Brevo sender is needed.

### Password recovery

Use **Forgot password?** on [Volunteer sign in](https://bicf-staging.onrender.com/review/) or open [Reset your password](https://bicf-staging.onrender.com/password-reset/). Approved volunteers get the link at the email address on their account. Site administrators other than the verified owner need another administrator's help. A link expires in 30 minutes. After a successful reset, sign in again with the new password. Existing sessions and previously issued links stop working.

Requests get a generic response. The site limits requests per address and across the service. A small in-process worker sends eligible links without storing them in the event outbox. A restart or provider failure may interrupt a request. If needed, wait a few minutes before trying again. Never share or log a reset link.

## Privacy pilot

* Each signup requires fresh agreement to the draft notice. The site stores its wording, version, agreement text and time with the booking. Edit the purpose on the sheet. Leadership still needs to approve the notice, legal grounds, access and retention before real use.
* Superusers can open [Privacy requests](https://bicf-staging.onrender.com/staff/privacy/). Verify identity privately before looking up an exact email. Review matches for shared addresses, protect third parties and arrange a secure handover. Erasure requires confirmation. Handle open bookings and approved accounts separately. Check paper copies, downloads and provider backups independently.
* [Retention](https://bicf-staging.onrender.com/staff/retention/) shows due counts and the last check. On staging the hourly GitHub workflow calls the authenticated scheduler. The BICF staging service also checks for expired entries at startup. If the check is overdue, inspect the workflow and run **Staging event reminders** on main. Missed checks catch up on the next successful run. Developers can preview with `python manage.py privacy_cleanup`. Use `--apply` for manual deletion on staging only.
* Bookings and answers expire 90 days after the event ends or a standalone form closes, unless a superuser sets a sheet period. Queued and sending messages delay removal. Finished message records expire after 30 days or earlier with the booking. Untouched unapproved account requests and prayer requests expire after 30 days. Contact messages expire 90 days after being marked resolved. Privacy activity records expire after 90 days. These are provisional test settings.

## Local development

Use Python 3.13 and Node 22 or later. Activate an isolated virtual environment, then run these commands from the repository root.

```sh
python -m pip install -r requirements.txt
npm ci --include=dev
npm run build
python manage.py migrate
python manage.py seed_events
python manage.py import_content
python manage.py setup_church_roles
python manage.py setup_event_groups
python manage.py createsuperuser
python manage.py runserver
```

Local development defaults to SQLite with the staging gate off. Keep the server on localhost. Use an isolated PostgreSQL database for concurrency tests. Configure DATABASE_URL through a private environment. Never point test runs at a live database. Rebuild TypeScript after editing frontend files.

`seed_events` imports the YAML sheets and associated event details, skips existing sheets and ignores demo counts. `import_content` reads Markdown, YAML, JSON and photos from src/content and public/media/bicf. It skips test-page and tracks imported revisions and settings. Repeat imports preserve CMS edits and deletions. The force option can overwrite edits. Wagtail images, generated sizes and document bytes live in PostgreSQL, including on Render. Monitor database space before adding many photos. Keep originals separately.

## Verification

Run `python manage.py makemigrations --check --dry-run` and `python manage.py test`. The two database locking tests require PostgreSQL. GitHub CI uses an ephemeral PostgreSQL service. The editor journey test exercises a ministry draft, photo, signup, event list, preview, publication and restoration.

For the deployed smoke test, install the optional Playwright Python package and Chromium in a development environment, then run `python scripts/check_preview.py`. It runs signed out and checks that private routes require sign-in. BICF_CHROMIUM may point to a compatible headless executable. This uses Chromium with phone presets and verifies both routes, service worker cache and offline directions. Physical Android installation, iOS Safari installation and standalone launch must still be checked on phones.

## Staging operations

The dedicated Neon Free project is weathered-frog-67965275. The Frankfurt Render Free web service is srv-dcet66c0916s73944k20. Auto-deploy is off. Push reviewed commits to main, check GitHub CI, run `render deploys create srv-dcet66c0916s73944k20 --confirm` and inspect `render deploys list srv-dcet66c0916s73944k20`. Render runs build.sh and start.sh. Startup applies migrations. It also refreshes the privacy page once if it still has the old test wording. Seed and role commands are explicit operations, separate from restarts. A fresh database also needs the default Wagtail site's hostname set to bicf-staging.onrender.com and port 443. Check /healthz/?db=1, the private routes, CMS and both visitor links after deployment. Allow time for cold starts.

Render supplies RENDER_EXTERNAL_HOSTNAME. Keep BICF_STAGING=1 and set SECRET_KEY and the dedicated TLS DATABASE_URL privately in Render. The Django email backend discards mail. The events outbox uses a local simulation without credentials. With BREVO_API_KEY and BREVO_SENDER_EMAIL set, email is real. Reserved test addresses, and everyone when BICF_LIVE_EMAIL=0, use [Brevo sandbox mode](https://developers.brevo.com/docs/using-sandbox-mode) instead. Organizer screens show Simulated for those. Retries reuse a [provider idempotency key](https://developers.brevo.com/docs/heterogenous-versions-batch-emails) and a unique local outbox record. Review ambiguous failures before any future live retry. Provider deduplication has a limited time window.

The hourly GitHub workflow invokes /tasks/tick/ using a dedicated BICF_STAGING_TICK Actions secret. Only its SHA-256 digest is stored in the Scheduler table. Rotate both together. A tick expires 24-hour offers, offers released places in queue order, schedules reminders within 48 hours and processes retries. Timing depends on Actions and cold starts. Check the workflow run history. The equivalent local command is `python manage.py process_notifications`.

### Hosting limits

Checked in the Render and Neon docs on 2026-12-24. Look them up again before relying on them.

* Neon Free allows 100 compute hours a month per project. At the smallest size (0.25 CU) that is about 400 hours awake. It also allows 5 GB of outgoing data and 1 GB of storage. When compute or data runs out, Neon suspends the database, so the site stops working until the next month. It sleeps after 5 idle minutes, and any query wakes it.
* Render's Hobby workspace includes 5 GB of outgoing traffic and 500 build minutes a month, shared by every project in the workspace. The Starter plan has 512 MB of memory.
* Nothing that runs by itself may query the database often. `/healthz/`, `/app/latest/` (asked every 45 seconds by open app pages) and requests from break-in scanners are answered without it. `staging/test_savings.py` checks this.
* Browsers keep public photos for a day and then ask whether they changed. Every request still checks that the photo is on a public page. The server keeps a copy of web-size photos on its temporary disk, because reading one from Neon transfers twice its size.
* Check usage with `neon projects get weathered-frog-67965275`. `compute_time_seconds` divided by 3600 is compute hours. Render shows bandwidth under Billing.

## Recovery and launch review

Before migrations or imports, back up only the dedicated database with a PostgreSQL client compatible with the Neon server. Use private libpq connection settings, TLS and a directory outside the repository. Run `pg_dump -Fc --no-owner --no-acl -f bicf.dump`. Keep the dump encrypted and access-controlled. To rehearse restoration, point libpq at an empty isolated recovery database and run `pg_restore --exit-on-error --no-owner --no-acl -d <recovery_database> bicf.dump`. Reconnect a private checkout to that copy, check migrations, page revisions, images, permissions and event totals. Keep mail disabled. A restore drill is still outstanding.

For a code rollback select the previous known-good deploy for this Render service. Check migration compatibility first. If necessary restore the matching backup to a separate database, validate it and switch staging only after approval. Revert code in Git without rewriting history. The earlier Astro work remains at ba65796. Never re-enable Pages or restore its publishing workflow.

Before a public launch, arrange volunteer and device testing, verify photographs, service and meeting details, agree on privacy and retention, decide who reads prayer requests, and move email from the shared sender to a church mailbox. Keep WEDOS, the current website, worship audio links, mail and DNS untouched until a separate cutover is approved. See [the build plan](BICF-PLAN.md).
