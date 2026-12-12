# BICF website build plan

Build a new Brno International Christian Fellowship website using the existing Crossroads design. Give visitors an installable mobile app and reliable event registrations. Let volunteers edit the site without code. Develop and verify the replacement independently of the live church site.

## Start with infrastructure

Set up a dedicated Neon Free database and Render staging service first using the installed CLIs. Surface any account or authorization issues immediately while the user is available. Start with free staging resources and confirm before incurring charges. Deploy and verify on the Render URL, separate from the church domain. Keep the environment private or restricted for testing and keep real attendee data out.

Repurpose the existing repository. Retire the public GitHub Pages demo and its publishing workflow, preserving the reference designs in Git history. Do not delete the repository. Use TypeScript for frontend behavior and Django templates for markup.

## What stays in place

- Leave WEDOS, WordPress, domain records, mailboxes and other domains untouched. Check upstream CMS edits before starting and preserve them in history.
- Build the new app in Python with Django and Wagtail. Port Crossroads into Django templates, retaining its visual identity, typography, responsive behavior, photos and useful frontend assets. Remove demo navigation from the new experience and distinguish sample events from real events.
- Keep worship playlists, audio streaming and the existing worship team workflow outside this build. Coordinate existing links with Martin before any future domain switch.
- Target a Render web service and Neon Postgres. Test with a separate database and synthetic registrations. Use Brevo’s HTTPS API for transactional email, sandbox first, then an explicitly approved test recipient list. Keep secrets server-side. No live mail, purchases, production deployment or changes to church infrastructure during development.

## Volunteer editing with Wagtail

Wagtail is the selected CMS. Use StreamField for draggable, reorderable Crossroads sections and Django templates for the published site and preview. No separate React editor or parallel Sveltia publishing workflow. Use Wagtail accounts, groups, drafts, previews, revision history and publishing permissions. Volunteers should need no GitHub credentials.

Prove the workflow on one ministry page, then extend it across the site. Let a volunteer add a photo and text, reorder an upcoming events section, attach a signup, preview a phone layout, publish to staging and restore the previous version. Keep fonts, color, spacing, navigation, responsive behavior and accessible headings under Crossroads control. Allow keyboard and touch reordering.

Write a repeatable import for the existing Markdown, YAML, JSON and media. Preserve URLs and relationships, ignore demo counts and test-only content, and avoid overwriting volunteer edits on repeat imports. Use durable storage for uploaded media when hosted. Keep organizer data separate from public content and source control. Use distinct editor and organizer permissions.

## First release

1. **Mobile installation.** Supply the manifest, appropriate icons, standalone launch and install guidance for Android and iPhone. Give visitors a useful offline fallback. Show when registration requires connectivity. Never cache private data, admin screens or registration responses. Test real-device installation when available and record any gaps.
2. **Registration.** Replace browser-only demo counts with real shared availability. Store each registration in Neon with its event, slot, contact details, consent and time. Validate deadlines, enforce capacity under concurrent requests, prevent duplicate submissions and handle retries gracefully. Use stable IDs so reordering or renaming a slot does not lose signups.
3. **Confirmation and cancellation.** After a successful commit, send an email with event details, an add-to-calendar option and a private cancellation link. Allow cancellation without an account. Show a confirmation screen before releasing a place so email scanners cannot cancel it. Retry failed sends without duplicating registrations or emails.
4. **Organizer tools.** Provide a private attendee list per event with slot totals, registration status and spreadsheet export. Restrict access to authorized organizers. Keep names and contact details out of public APIs, logs and cached pages. Include a way to identify failed emails.
5. **Content handover.** Test the editor with volunteers, verify ministry copy, photos, service times and directions, and check accessibility and mobile performance. Audit existing contact and prayer forms for demo-only behavior before launch. Never show a false success message.

## Follow-up features in scope

- Automatic waitlists for full slots. Explain when someone is waitlisted. Offer a released place to the next eligible person, handle expiry and prevent overbooking.
- Scheduled event reminders and event-change or cancellation notices for the affected people. Exclude canceled registrations from reminders. Use email first. Treat opt-in web push as a separate channel decision.

## Verification and release

Demonstrate the full path with test data, including two people claiming the last place, duplicate requests, failed mail and retry, calendar dates in Prague time, cancellation, waitlist promotion, organizer permissions and exports. Verify actual delivery separately from sandbox validation. Document setup, migrations, backup and restore, access handover and rollback. Report what was tested locally, in staging and on devices.

February 1 was a target, subject to readiness. Get review before switching domains. Preserve email routing and working links. Keep the previous site available for rollback.

## Future enhancements

\* Retreat invoice generation is an idea for later discussion only. Do not build it in this scope.
