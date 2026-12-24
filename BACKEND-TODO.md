# BICF Crossroads backend backlog

Paused by Henry on 2026-12-13. This is a handoff, not approval to start these items. Password recovery is the only work selected for this pass.

Read [BICF-PLAN.md](BICF-PLAN.md) for scope and [README.md](README.md) for setup, access, deployment and recovery. Check current code and deployment before relying on these notes. Keep the existing signup, cancellation, waitlist, calendar, export and privacy features.

## Boundaries for the next agent

- Use the dedicated BICF Render and Neon staging resources. Leave the live church site, WordPress, WEDOS, DNS, mailboxes, worship audio and other projects alone. No paid changes or production cutover without approval.
- On 2026-12-24 Henry decided that staging is tested for real: signups, updates, contact notices and volunteer password resets send real email. The personal Brevo account is shared with Autumn. Never change shared sender settings or use another project’s credentials.
- BICF leadership still has to approve data collection, access, notice wording and retention. Test periods are provisional. Do not put personal data, reset links or secrets in issues, logs or Git.

## Before public launch

| Work | Current starting point | Acceptance checks |
| --- | --- | --- |
| Church email and hosting | `bicf/settings.py`, `events/notifications.py`, `events/inbox.py`, `staging/recovery_mail.py`. [Render Free](https://render.com/docs/free) blocks outbound SMTP on both [WEDOS ports](https://kb.vedos.cz/en/email/smtp-pop3-imap/) 587 and 465. Recheck before choosing hosting. | Agree a hosting plan that supports the church mailbox. Keep staging isolated. Test signup, cancellation, waiting list, reminder, event change, failed delivery, retry and password reset with approved recipients. Verify the actual sender and inbox delivery. |
| Reliable scheduling | `bulletin/ticker.py` runs due work while the site is awake. `.github/workflows/staging-events.yml` wakes it, often hours late. `/admin/alerts/timer/` connects an outside timer and Alerts warns when wake-ups are overdue. | Connect a punctual timer or an always-on host. Prove retries, reminder timing, offer expiry and cleanup catch up without duplicates. Exclude unpublished events both when queuing reminders and when sending previously queued reminders. |
| Backup and restore | See README recovery instructions. Neon holds Wagtail uploads as well as application data. A full restore rehearsal is outstanding. | Automate encrypted, access-controlled backups. Restore to a separate empty database with sending disabled. Check revisions, images, accounts, permissions and signup totals. Document who restores, how long it takes and how to avoid restoring expired personal data. |
| Contact enquiries | Open on staging. Messages go to Inbox, and `church/notify.py` emails the Contact inbox group a link. | Agree who is in the group. Let that group mark messages as answered; today only superusers can, at `/staff/retention/`. |
| Prayer requests | Open on staging. The owner reads requests until leadership names a prayer team and a church mailbox. `BICF_PRAYER_FORM=0` closes the box. | Restrict access to the approved team. Test denial for ordinary editors and event organisers. Keep prayer text out of notifications and logs. Verify deletion. |
| Spam and abuse | Review `bicf/gate.py`, `events/forms.py` and `church/forms.py`. Existing throttles and form checks are a starting point. | Test repeated submissions, retries, malformed input and bursts from a shared church Wi-Fi connection. Add controls where needed without blocking unrelated visitors. |

## Decide with organisers

- [ ] **Booking management** — lists and CSV/XLSX exports already exist. Consider correcting answers, moving a booking between slots and resending confirmations. Check permissions, capacity locks, waiting list order, duplicate sends and audit history. Start with `events/services.py` and `events/views.py`.
- [ ] **Attendance** — ask whether organisers need mobile check-in. Keep attendance separate from booking status and agree who can see it and when it expires.
- [ ] **Retreat invoices** — future discussion only. Ask the treasurer about their process before proposing a design.

## Verification when work resumes

Use an isolated test database. Run the Django suite on PostgreSQL for the locking tests, check migrations and build TypeScript when relevant. Keep commits scoped. For an authorised staging deployment, verify the exact commit, run `scripts/check_preview.py`, exercise the changed workflow, and remove only the synthetic data created for that test.
