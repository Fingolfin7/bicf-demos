# Brno International Christian Fellowship

Crossroads runs on Django 5.2, Wagtail 7.4 and TypeScript. The [private preview](https://bicf-staging.onrender.com/) and [mobile installation guide](https://bicf-staging.onrender.com/install/) use the same sign-in. These are isolated staging resources. Use only fictional details and addresses ending in @example.test. Contact and prayer submissions are disabled on staging.

## Access and editing

The owner can choose the reviewer password interactively from the configured Windows checkout with `./scripts/set-staging-password.ps1`. For the site administrator use `./scripts/set-staging-password.ps1 -Account bicf-owner`. These commands require the Neon CLI account for this project. They invalidate existing sessions for that account. Never paste passwords or database URLs into a link, issue, build log or chat.

* Sign in as a reviewer to view pages. Visit `/install/` on a phone in a regular browser tab. Reopen the installed app online to sign in again if required.
* In `/admin/`, create individual Wagtail accounts. **Editors** can publish pages, edit church details and menus, manage weekly groups and choose or upload photos. For draft-only work create a group with admin access and add/change page permissions but no publish permission.
* Try Pages → Home → Young adults → Edit. Add a Photo and Text, choose Upcoming events and a Sign-up sheet, then drag the sections or use the move controls. Check the phone preview, save a draft and publish. In History, select an older revision, review it and publish the restored version. Check navigation and links on the published page.
* Event editors with staff access use `/staff/events/event/` to edit dates, options and capacities. Keep each event address stable. Rename or reorder existing options in place. Mark unused options inactive. A linked Wagtail listing and a registration sheet are separate records. Check both when changing the program. Make time, location or cancellation changes through the event admin so it queues notices.
* **Event organizers** use `/organizer/events/` for totals, registrations, failed notices and CSV/XLSX exports. Staff with this group can retry failed notifications at `/staff/events/notification/`. Never store exports in Git. Remove group access or deactivate departing users. Editors do not automatically get organizer access.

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

For the deployed smoke test, install the optional Playwright Python package and Chromium in a development environment, then run `python scripts/check_preview.py`. It prompts for the reviewer's password. BICF_CHROMIUM may point to a compatible headless executable. This uses Chromium with phone presets and verifies both routes, service worker cache and offline directions. Physical Android installation, iOS Safari installation and standalone launch must still be checked on phones.

## Staging operations

The dedicated Neon Free project is weathered-frog-67965275. The Frankfurt Render Free web service is srv-dcet66c0916s73944k20. Auto-deploy is off. Push reviewed commits to main, check GitHub CI, run `render deploys create srv-dcet66c0916s73944k20 --confirm` and inspect `render deploys list srv-dcet66c0916s73944k20`. Render runs build.sh and start.sh. Startup applies migrations. Seed and role commands are explicit operations, separate from restarts. A fresh database also needs the default Wagtail site's hostname set to bicf-staging.onrender.com and port 443. Check /healthz/, the login gate, CMS and both visitor links after deployment. Allow time for cold starts.

Render supplies RENDER_EXTERNAL_HOSTNAME. Keep BICF_STAGING=1 and set SECRET_KEY and the dedicated TLS DATABASE_URL privately in Render. The Django email backend discards mail. The events outbox uses a local simulation without credentials. With dedicated BREVO_API_KEY and BREVO_SENDER_EMAIL values, requests always use [Brevo sandbox mode](https://developers.brevo.com/docs/using-sandbox-mode). Sent status means simulation or sandbox acceptance only. Retries reuse a [provider idempotency key](https://developers.brevo.com/docs/heterogenous-versions-batch-emails) and a unique local outbox record. Review ambiguous failures before any future live retry. Provider deduplication has a limited time window.

The hourly GitHub workflow invokes /tasks/tick/ using a dedicated BICF_STAGING_TICK Actions secret. Only its SHA-256 digest is stored in the Scheduler table. Rotate both together. A tick expires 24-hour offers, offers released places in queue order, schedules reminders within 48 hours and processes retries. Timing depends on Actions and cold starts. Check the workflow run history. The equivalent local command is `python manage.py process_notifications`.

## Recovery and launch review

Before migrations or imports, back up only the dedicated database with a PostgreSQL client compatible with the Neon server. Use private libpq connection settings, TLS and a directory outside the repository. Run `pg_dump -Fc --no-owner --no-acl -f bicf.dump`. Keep the dump encrypted and access-controlled. To rehearse restoration, point libpq at an empty isolated recovery database and run `pg_restore --exit-on-error --no-owner --no-acl -d <recovery_database> bicf.dump`. Reconnect a private checkout to that copy, check migrations, page revisions, images, permissions and event totals. Keep mail disabled. A restore drill is still outstanding.

For a code rollback select the previous known-good deploy for this Render service. Check migration compatibility first. If necessary restore the matching backup to a separate database, validate it and switch staging only after approval. Revert code in Git without rewriting history. The earlier Astro work remains at ba65796. Never re-enable Pages or restore its publishing workflow.

Before a public launch, arrange volunteer and device testing, verify photographs, service and meeting details, agree on privacy and retention, review contact and prayer handling, and approve a separate mail test. Keep WEDOS, the current website, worship audio links, mail and DNS untouched until a separate cutover is approved. See [the build plan](BICF-PLAN.md).
