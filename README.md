# BugBounty Hub

**A full-stack bug bounty management platform, built with Django.**

Organizations publish authorized security-testing programs with a clear scope
and rules. Researchers find a program, submit structured vulnerability
reports and follow each one through triage. Organizations review reports,
set severity, message researchers and record reward decisions.
Administrators oversee users, programs, disputes and the audit log.

It is a complete, locally runnable application: one Django project with
server-rendered pages and a SQLite database, covered by 714 automated tests.

> **Learning and demonstration project.** It runs locally, processes no
> payments, and nothing in it authorizes testing of any real system. All demo
> organizations, people and findings are fictional (`.example` domains).

![Program marketplace](docs-assets/screenshots/02-programs.png)

## Contents

- [The problem it addresses](#the-problem-it-addresses)
- [Key features](#key-features)
- [Screenshots](#screenshots)
- [Technology stack](#stack)
- [Architecture](#architecture)
- [Quick start with demo data](#quick-start-with-demo-data)
- [First-time setup](#first-time-setup-windows-powershell)
- [Security baseline](#security-baseline)
- [Deployment status](#deployment-status)
- [Current limitations](#current-limitations)

## The problem it addresses

Vulnerability disclosure only works when both sides share the same rules.
Researchers need to know exactly what they may test, and organizations need
reports they can reproduce, prioritize and answer. BugBounty Hub puts the
whole lifecycle in one place: a published scope, a structured report form,
a tracked triage workflow with history and messages, severity and reward
decisions, and a route for disputes. Every important action is written to an
audit log.

## Key features

| Area | What it does |
| --- | --- |
| **Programs** | Organizations draft programs with description, scope assets, exclusions, testing rules, disclosure policy and optional reward ranges by severity (USD, EUR, XAF). A publish checklist, pause/resume/close, and numbered revisions for changes after publishing. |
| **Marketplace** | Public program directory with search and filters by asset type, rewards and currency. Program pages show scope, rules, rewards and median response time. |
| **Reports** | Private drafts, then submission with title, affected asset and URL, category (CWE-mapped), suggested severity, steps to reproduce, impact, a text proof of concept and suggested remediation. Each report gets a reference such as `BB-2026-00001`. |
| **Triage** | Organization triage queue and workspace: status workflow (triaging, needs information, accepted, duplicate, rejected, resolved and more), final severity, duplicate linking, messages to the researcher and internal notes. |
| **Rewards and disputes** | Reward decisions recorded per report (records only; no money moves). Researchers can dispute an outcome; administrators resolve disputes. |
| **Dashboards** | Separate dashboards for researchers, organization owners and administrators, with report counts and response-time metrics. |
| **Administration** | Manage users (suspend, restore, temporary password), organizations, programs, vulnerability categories, read-only report access (every view logged) and the audit log. |
| **Security** | Role-based permissions, Argon2 password hashing, sign-in lockout, enforced Content Security Policy, CSRF protection, security headers and an append-only audit log. |
| **Optional learning features** | Off by default: a private Practice Journey with fictional practice cases and write-up challenges, feedback and notifications, and an opt-in researcher showcase with curated, non-competitive recognition. See [Optional learning features](#optional-learning-features-off-by-default). |

## Screenshots

All screenshots show the real application running on fictional demo data.

| | |
| --- | --- |
| ![Home page](docs-assets/screenshots/01-home.png) **Home page** | ![Program details](docs-assets/screenshots/03-program-detail.png) **Program details: scope, rules and rewards** |
| ![Researcher dashboard](docs-assets/screenshots/04-researcher-dashboard.png) **Researcher dashboard** | ![Report submission](docs-assets/screenshots/05-report-submission.png) **Submitting a vulnerability report** |
| ![Report details](docs-assets/screenshots/06-report-detail.png) **Report details, as the researcher sees them** | ![Triage workspace](docs-assets/screenshots/09-triage-workspace.png) **Organization triage workspace** |
| ![Organization dashboard](docs-assets/screenshots/07-organization-dashboard.png) **Organization dashboard** | ![Triage queue](docs-assets/screenshots/08-triage-queue.png) **Triage queue** |
| ![Admin dashboard](docs-assets/screenshots/10-admin-dashboard.png) **Administrator dashboard** | |

## Stack

| Component | Version |
| --- | --- |
| Python | 3.14.11 |
| Django | 5.2.20 (LTS, security fixes until April 2028) |
| django-csp | 4.0 (Content Security Policy; Django 5.2 has none built in) |
| argon2-cffi | 25.1.0 (Argon2 password hashing) |
| python-dotenv | 1.2.4 (reads `.env`) |
| django-axes | 9.1.0 (sign-in lockout after repeated failures) |
| Bootstrap | 5.3.9, served from `static/vendor/`, no CDN |
| Dev tools | coverage 7.18.0, ruff 0.17.7, pip-audit 2.10.1 |

All Python packages are pinned exactly in `requirements.txt` and
`requirements-dev.txt`.

## Architecture

- **One Django project, server-rendered.** Pages are Django templates styled
  with Bootstrap 5 and a small design system (`static/css/app.css`). There
  is no separate front-end build or API layer.
- **Apps by domain.** `accounts` (users, roles, sign-in), `organizations`,
  `programs`, `reports` (workflow, triage, rewards, disputes), `dashboards`,
  `platform_admin`, `audit`, `core`, plus the optional `journey`, `feedback`
  and `showcase` apps.
- **Business rules in service modules.** Views stay thin; status changes and
  permission checks go through each app's services, and important actions
  call `audit.record_event()`.
- **Data.** SQLite through the Django ORM, with database constraints for
  important rules. The database file is chosen by `SQLITE_FILENAME`, so the
  demo can run on its own copy (`demo.sqlite3`) beside your own data.
- **Permissions.** Three roles (researcher, organization owner, administrator)
  enforced in view mixins and services. A permission-matrix test requests
  every page as each kind of user.
- **Settings.** `config/settings/base.py` holds shared settings;
  `development.py` is the laptop default and `deployment.py` adds HTTPS-only
  settings (HSTS, secure cookies) for a future deployment.

## Quick start with demo data

From the project folder in PowerShell, with the virtual environment set up
(see "First-time setup" below):

```powershell
$env:SQLITE_FILENAME = "demo.sqlite3"
.\.venv\Scripts\python.exe manage.py reset_demo --yes
.\.venv\Scripts\python.exe manage.py runserver
```

Open http://127.0.0.1:8000/. The demo lives in its own `demo.sqlite3`; your
`db.sqlite3` is never touched. `reset_demo` prints one password that works for
every demo account (keep it locally, for example in `demo-credentials.txt`,
which Git ignores). Run the same three commands at any time to start over with
fresh data.

| Sign in as | To see |
| --- | --- |
| *(not signed in)* | Home page, program marketplace with search and filters, program pages |
| `amina@demo.example` (researcher) | Dashboard, My reports, report pages with messages, submitting a report, disputes |
| `owner.shop@demo.example` (organization owner) | Organization dashboard with response times, Manage programs (publish, revisions, retire assets), Triage queue and workspace (status, severity, messages, internal notes, duplicates, rewards) |
| `admin@demo.example` (administrator) | Admin dashboard, disputes, users (suspend, temporary password), organizations, programs (suspend), reports (logged views), categories, audit log |

Other demo accounts: researchers `boris`, `chloe`, `diego`, `esther`, `farid`,
`grace`, `hugo`; owners `owner.fintech`, `owner.clinic`, `owner.saas` (all
`@demo.example`).

To go back to your own data, open a new PowerShell window (so
`SQLITE_FILENAME` is not set) and run `.\.venv\Scripts\python.exe manage.py runserver`.

## First-time setup (Windows, PowerShell)

Requires Python 3.14 (installed per user from python.org, with the `py`
launcher) and Git. Run these from the project folder.

1. Allow the virtual-environment activation script (once per Windows user):

   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```

2. Create and activate the virtual environment:

   ```powershell
   py -3.14 -m venv .venv
   ```

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

3. Install the pinned packages:

   ```powershell
   python -m pip install -r requirements-dev.txt
   ```

4. Create your local `.env` from the example, then put a new secret key in
   `DJANGO_SECRET_KEY`:

   ```powershell
   Copy-Item .env.example .env
   ```

   ```powershell
   python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
   ```

5. Create the database:

   ```powershell
   python manage.py migrate
   ```

6. Create the first platform administrator. It asks for an email, a display
   name and a password (typed invisibly, at least 12 characters). There is no
   web page for creating administrators.

   ```powershell
   python manage.py createsuperuser
   ```

7. Start the development server and open http://127.0.0.1:8000:

   ```powershell
   python manage.py runserver
   ```

Researchers register at http://127.0.0.1:8000/accounts/register/.
In development only, Django's admin site is at http://127.0.0.1:8000/dev-admin/
(administrators only). It does not exist in deployment settings.

## Accounts and sign-in

- Five failed sign-ins for the same email from the same IP address lock that
  pair for 15 minutes; another attempt while locked restarts the 15 minutes.
  Letter case in the email does not matter.
- Clear a lockout early (for that email from every IP address):

  ```powershell
  python manage.py unlock_account someone@example.com
  ```

- A suspended (inactive) account cannot sign in, and an already signed-in
  session ends on its next page load. Administrators suspend and restore
  accounts in the administrator area (**Administration → Users**). An
  administrator cannot suspend their own account.
- Sessions last 8 hours.
- Sign-ins, failures, lockouts, unlocks, sign-outs, registrations, profile and
  password changes, administrator creation, and account suspension and
  reactivation (with the administrator who did it) are written to the audit
  log, shown in the administrator area under **Administration → Audit log**.

## Organizations

- Any signed-in user who is not an administrator can create one organization
  at http://127.0.0.1:8000/org/new/ and becomes its owner. The account stays a
  researcher too.
- The owner sees an **Organization** menu with the overview (`/org/`) and the
  organization profile (`/org/profile/`).
- Organization names must be unique (letter case ignored). Organizations
  cannot be deleted. Administrators cannot create or manage organizations.
- Creating and editing an organization is written to the audit log.

## Programs

- An organization owner manages programs at http://127.0.0.1:8000/org/programs/
  (also under the **Organization** menu). New programs start as drafts that
  only the owner can see.
- Each draft has Details, Rules, Scope and Rewards tabs. Reward ranges are
  optional; USD and EUR allow cents, XAF whole francs only. Amounts are records:
  no money moves.
- The **Publish** tab shows the checklist (an in-scope asset, exclusions,
  testing rules, disclosure policy) and publishes, pauses, resumes and closes.
  Changes to a published program's rules, scope or rewards are saved as
  numbered revisions. Assets of published programs are retired, not deleted.
- Anyone can browse published programs at http://127.0.0.1:8000/programs/.

## Reports

- Researchers open a published program and choose **Submit report**. Drafts
  are private and can be incomplete; submitting assigns a reference such as
  `BB-2026-00001`. **My reports** lists them; each report page shows its
  history and messages.
- Organization owners work through **Organization → Triage queue**: change
  status, set the final severity, message the researcher or add internal notes.
- Nobody can report to their own organization's programs, and administrators
  cannot submit reports.

## Rewards, disputes and dashboards

- Owners record a reward decision on Accepted or Resolved reports (a record
  only; no money moves). Researchers can dispute an outcome; administrators
  resolve disputes at http://127.0.0.1:8000/platform/disputes/.
- Dashboards: `/dashboard/` for researchers, `/org/` for organization owners,
  `/platform/` for administrators, with report counts and response times.

## Administrator area

Administrators (created with `python manage.py createsuperuser`) get an
**Administration** menu: users (suspend, restore, temporary password),
organizations, programs (suspend, restore), reports (read-only, every view
logged), vulnerability categories and the audit log.

### Demo data (development only)

```powershell
python manage.py seed_demo
```

Creates fictional accounts (`@demo.example`), four organizations, six
programs and 42 reports in every status, with rewards and disputes. It prints one password for the new demo accounts. It never changes or
deletes existing data and only runs with DEBUG on.

To keep demo data in its own database and rebuild it from scratch at any time
(your `db.sqlite3` is never touched):

```powershell
$env:SQLITE_FILENAME = "demo.sqlite3"
python manage.py reset_demo --yes
python manage.py runserver
```

When the optional learning features below are switched on while seeding,
`seed_demo` also adds demo practice progress, coaching templates, a thank-you
note, one recognition award and one nomination. It never creates or
publishes a researcher's showcase.

## Optional learning features (off by default)

Three groups of features ship switched off. Each one is controlled by its own
setting in `.env`, or by an environment variable set before starting the
server. While a feature is off, its pages return 404 and nothing about it is
shown anywhere.

| Setting | Turns on |
| --- | --- |
| `JOURNEY_ENABLED=true` | **Practice Journey**: private practice cases on fictional organisations, milestones, and write-up challenges with automatic feedback. Progress is visible only to the researcher; written answers are never stored. |
| `FEEDBACK_ENABLED=true` | **Feedback**: notification centre, coaching templates for organisations, thank-you notes, "Your report outcomes, explained", and optional practice reminders (also need the Journey). |
| `SHOWCASE_ENABLED=true` | **Showcase and recognition**: an opt-in public page where a researcher shows chosen milestones and recognitions (private until they publish it, and they can unpublish it at once), plus administrator-curated recognition that organisations can nominate for. |

After switching a feature on for an existing database, run
`python manage.py migrate` once to create its tables.

To try them with demo data, switch them on in the same PowerShell window
before building the demo, so `reset_demo` also adds demo practice progress
and recognition:

```powershell
$env:JOURNEY_ENABLED = "true"; $env:FEEDBACK_ENABLED = "true"; $env:SHOWCASE_ENABLED = "true"
```

Then run the three demo commands from
[Quick start with demo data](#quick-start-with-demo-data).

## Daily commands

Run the tests:

```powershell
python manage.py test
```

Tests with a coverage report:

```powershell
python -m coverage run manage.py test; python -m coverage report
```

Lint and format check:

```powershell
ruff check .; ruff format --check .
```

Django system checks, including the deployment security checks:

```powershell
python manage.py check
```

```powershell
python manage.py check --deploy --settings=config.settings.deployment
```

Check pinned packages for known vulnerabilities:

```powershell
pip-audit -r requirements-dev.txt
```

## Project layout

```
config/            Project package: URLs, WSGI/ASGI
  settings/
    base.py          Shared settings (security headers, CSP, SQLite, auth)
    development.py   Laptop settings (DEBUG on, plain HTTP); the default
    deployment.py    Future HTTPS deployment (HSTS, Secure cookies)
accounts/          User model, registration, sign-in, profile, lockout, unlock command
audit/             Append-only AuditLog and record_event()
organizations/     Organizations, owner membership
programs/          Programs, scope assets, reward tiers, revisions, categories, money helpers
reports/           Reports, workflow service, triage, messages, rewards, disputes
dashboards/        Researcher, organization and administrator dashboards; metrics
platform_admin/    Administrator area (users, organizations, programs, reports, audit, categories)
journey/           Practice Journey: services, views, write-up challenges; reviewed content in journey/content/
feedback/          Notifications, coaching templates, thank-you notes, outcomes, practice reminders
showcase/          Opt-in public showcase and curated recognition
core/              Home page, CSP report endpoint, seed_demo and reset_demo commands
templates/         base.html (shared layout), error pages, form includes
static/            css/app.css (the design system), img/favicon.svg, js/app.js, vendor/bootstrap-5.3.9
Docs/              Deployment assessment
docs-assets/       Screenshots and portfolio material (thumbnail, description)
```

## Settings and environment

Settings are read from `.env` (ignored by Git). `.env.example` lists every
variable:

| Variable | Meaning |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required. Long random string; never commit it. |
| `DJANGO_DEBUG` | `true` on the laptop. Deployment settings force it off. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated host names. |
| `SQLITE_FILENAME` | Database file in the project folder, default `db.sqlite3`. |
| `JOURNEY_ENABLED` | `true` turns on the Practice Journey. Default off. |
| `FEEDBACK_ENABLED` | `true` turns on the feedback features. Default off. |
| `SHOWCASE_ENABLED` | `true` turns on the showcase and recognition. Default off. |

`manage.py` uses `config.settings.development` unless `DJANGO_SETTINGS_MODULE`
says otherwise.

## Security baseline

Important notes for anyone running it:

- **Local use only.** The development settings run with `DEBUG` on and
  Django's development server. Do not expose them to a network.
- **Keep `.env` private.** It holds your secret key and is ignored by Git.
- **Demo accounts share one password**, printed once by `seed_demo` or
  `reset_demo`. Use them only on your own machine.
- **Authorized testing only.** Programs in the demo are fictional; nothing
  here authorizes testing any real system.

Built-in protections:

- Passwords hashed with Argon2; minimum length 12.
- Headers on every response: `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`,
  `X-Frame-Options: DENY`.
- Content Security Policy **enforced**: only the site's own scripts (with a
  per-request nonce), styles and images load. Violations are blocked and
  reported to `/csp-report/`, which writes a short line to the console log.
- Friendly 400, 403, 404, 500 and "form expired" pages without technical
  details.
- Tests request every page as six kinds of user (visitor, two researchers, two
  organization owners, administrator) and check the result, the security
  headers and basic accessibility.
- No inline JavaScript, event-handler attributes or inline styles in templates;
  scripts load from static files with a per-request nonce. Tests check this.
- HTTPS redirect, HSTS and Secure cookies are enabled only in
  `deployment.py`, because the laptop runs plain HTTP.

## Deployment status

BugBounty Hub has **not been deployed**. It has been built and tested only as
a local application on Windows, using Django's development server and
SQLite. It has not been production-tested, load-tested or independently
security-assessed. `config/settings/deployment.py` prepares HTTPS-only
settings, checked with `manage.py check --deploy`, but they have never run on
a server.

## Current limitations

What a public production deployment would still need is listed in
[`Docs/DEPLOYMENT_ASSESSMENT.md`](Docs/DEPLOYMENT_ASSESSMENT.md).

- **No file attachments.** Evidence is text only, by design for this version; secure file uploads were deferred.
- **Local only.** Runs on one laptop with SQLite and Django's development server. There is no production hosting, email or payment processing: rewards are recorded, never paid.
- **In-app only.** Notifications and practice reminders appear only inside the site.
- **Write-up feedback is automatic and keyword-based.** It points out likely gaps but cannot judge writing quality fully. Administrators do not give written feedback on write-ups, because that would require storing researchers' answers.
- **Not built.** A knowledge library and other planned learning ideas are not part of this version.
- **Deployment check warning.** `check --deploy` shows `security.W021` (HSTS preload). This is deliberate for a project that is not deployed.
- **Older databases.** A database created before the learning features needs `python manage.py migrate` before any of them is switched on.

