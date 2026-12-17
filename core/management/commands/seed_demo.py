"""Development-only demo data (Revision 4 section 2.9).

    python manage.py seed_demo

Creates fictional accounts, organizations, programs and about 40 reports in
every status, all through the same services the pages use, so every rule,
revision, history row and audit entry applies.

Safety:
  * refuses to run unless DEBUG is on (development settings only);
  * never changes or deletes existing records: anything that already exists
    (matched by email, organization name or program title) is left alone;
  * one random password for all new demo accounts, printed once. Existing demo
    accounts keep their password unless --reset-passwords is given.
Demo emails use the reserved example domain demo.example; scopes use .example
hosts, which can never point at a real system.

Practice Journey (owner decision D7): when JOURNEY_ENABLED is on and practice
content is published, two demo researchers get practice progress through the
journey services: Amina partway through, Boris with the first chapter
complete. A researcher who already has practice progress is left alone.

Feedback features (owner decision D8): when FEEDBACK_ENABLED is on, each demo
organization without templates gets two coaching templates copied from the
platform starters, and one accepted or resolved demo report without a note
gets a thank-you note. Existing templates and notes are left alone.
"""

import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from organizations.models import Organization
from organizations.services import create_organization
from programs import services as program_services
from programs.models import Program, VulnerabilityCategory
from reports import services as report_services
from reports.models import Report

DOMAIN = "demo.example"

ADMIN = ("admin", "Demo Administrator")
RESEARCHERS = [
    ("amina", "Amina N."),
    ("boris", "Boris K."),
    ("chloe", "Chloé M."),
    ("diego", "Diego R."),
    ("esther", "Esther T."),
    ("farid", "Farid A."),
    ("grace", "Grace O."),
    ("hugo", "Hugo L."),
]
# (owner login, organization name, description, website)
ORGANIZATIONS = [
    ("owner.fintech", "Kribi Pay", "Mobile payments for small businesses.", "https://pay.example"),
    ("owner.shop", "Douala Market", "Online marketplace for local sellers.", "https://shop.example"),
    ("owner.clinic", "Littoral Clinic", "Patient portal for a regional clinic.", "https://clinic.example"),
    ("owner.saas", "Mungo Cloud", "Project management software as a service.", "https://saas.example"),
]
DEMO_REASON = "Reviewed against the program rules; see the demo notes."
# Paths after submission. Besides statuses: "reply" is a researcher reply to
# Needs information, "reward" records the reward decision, "dispute" opens a
# dispute, "resolve" and "reopen" are the administrator resolving it.
SCENARIOS = [
    ("draft",),
    ("submitted",),
    ("triaging",),
    ("needs_info",),
    ("triaging", "needs_info", "reply"),
    ("triaging", "accepted", "reward"),
    ("accepted", "reward", "resolved"),
    ("triaging", "accepted", "resolved", "reward", "closed"),
    ("duplicate",),
    ("triaging", "rejected", "dispute"),
    ("out_of_scope",),
    ("triaging", "not_reproducible"),
    ("informational",),
    ("rejected", "closed", "dispute", "resolve"),
    ("informational", "dispute", "reopen"),
]
REPORT_TITLES = [
    ("Other users' invoices readable by changing the ID", "high"),
    ("Stored cross-site scripting in profile name", "medium"),
    ("SQL injection in search filter", "critical"),
    ("Password reset token does not expire", "medium"),
    ("Open redirect after sign-in", "low"),
    ("Server-side request forgery in image import", "high"),
    ("Missing CSRF protection on email change", "medium"),
]
RULES = {
    "exclusions": (
        "Denial of service, volumetric or rate-limit testing.\n"
        "Social engineering and physical attacks.\n"
        "Missing security headers without a demonstrated impact."
    ),
    "testing_rules": (
        "Use only accounts you created yourself.\n"
        "No automated scanning faster than 5 requests per second.\n"
        "Stop and report as soon as you can access another user's data."
    ),
}
# (organization, title, summary, status, currency, tiers in whole units, assets)
PROGRAMS = [
    (
        "Kribi Pay",
        "Kribi Pay Wallet",
        "Find vulnerabilities in our wallet API and web app.",
        "published",
        "XAF",
        {
            "low": (10_000, 50_000),
            "medium": (50_000, 200_000),
            "high": (200_000, 750_000),
            "critical": (750_000, 2_000_000),
        },
        [
            ("api", "api.pay.example", True, "Version 2 only"),
            ("domain", "wallet.pay.example", True, ""),
            ("domain", "legacy.pay.example", False, "Being decommissioned"),
        ],
    ),
    (
        "Douala Market",
        "Douala Market Storefront",
        "Our buyer and seller web shop.",
        "published",
        "USD",
        {"medium": (100, 500), "high": (500, 2_000), "critical": (2_000, 7_500)},
        [("wildcard", "*.shop.example", True, ""), ("mobile_app", "Douala Market Android app", True, "")],
    ),
    (
        "Douala Market",
        "Seller Payouts",
        "The payouts service for marketplace sellers.",
        "paused",
        "USD",
        {"high": (750, 3_000), "critical": (3_000, 10_000)},
        [("url", "https://payouts.shop.example", True, "")],
    ),
    (
        "Littoral Clinic",
        "Patient Portal",
        "Appointments and results for patients.",
        "published",
        "EUR",
        {"low": (50, 150), "medium": (150, 600), "high": (600, 2_500), "critical": (2_500, 6_000)},
        [
            ("domain", "portal.clinic.example", True, "Use the test patient you register"),
            ("ip_range", "203.0.113.0/28", False, "Hospital network: never test"),
        ],
    ),
    (
        "Mungo Cloud",
        "Mungo Cloud Platform",
        "Our multi-tenant project management platform.",
        "published",
        "USD",
        {},
        [("wildcard", "*.saas.example", True, ""), ("source_code", "github.example/mungo/agent", True, "")],
    ),
    (
        "Mungo Cloud",
        "Mungo Legacy API",
        "The retired v1 API.",
        "closed",
        "USD",
        {},
        [("api", "v1.saas.example", True, "")],
    ),
]


class Command(BaseCommand):
    help = "Create fictional demo accounts, organizations and programs (development only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset-passwords",
            action="store_true",
            help="Also give existing demo accounts the new password printed at the end.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DEBUG on (development settings).")
        self.password = secrets.token_urlsafe(12)
        self.reset = options["reset_passwords"]
        self.created = {"accounts": 0, "organizations": 0, "programs": 0, "reports": 0}
        self.practice_records = 0
        with transaction.atomic():
            self.admin = self.account(*ADMIN, admin=True)
            self.researchers = [self.account(login, name) for login, name in RESEARCHERS]
            owners = {}
            for login, org_name, description, website in ORGANIZATIONS:
                owners[org_name] = self.organization(login, org_name, description, website)
            for index, spec in enumerate(PROGRAMS):
                self.program(owners, index, *spec)
            self.journey_note = self.practice_progress()
            self.feedback_note = self.feedback_examples()
            self.showcase_note = self.recognition_examples()
        self.report()

    def account(self, login, display_name, admin=False):
        User = get_user_model()
        email = f"{login}@{DOMAIN}"
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            create = User.objects.create_superuser if admin else User.objects.create_user
            user = create(email=email, password=self.password, display_name=display_name)
            self.created["accounts"] += 1
        elif self.reset:
            user.set_password(self.password)
            user.save(update_fields=["password"])
        return user

    def organization(self, login, name, description, website):
        owner = self.account(login, f"{name} owner")
        existing = Organization.objects.filter(name=name).first()
        if existing is not None:
            if not existing.memberships.filter(user=owner).exists():
                raise CommandError(f"An organization called {name!r} already exists and is not a demo one.")
            return owner
        create_organization(owner, name=name, description=description, website=website)
        self.created["organizations"] += 1
        return owner

    def program(self, owners, index, org_name, title, summary, status, currency, tiers, assets):
        owner = owners[org_name]
        existing = Program.objects.filter(organization__name=org_name, title=title).first()
        if existing is not None:
            # Programs from an earlier run get reports only while they can accept them.
            if existing.status == "published" and not existing.reports.exists():
                self.reports(existing, owner, index)
            return
        svc = program_services
        program = svc.create_program(
            owner,
            title=title,
            summary=summary,
            description=f"{summary}\n\n{title} is a fictional demo program.",
        )
        for asset_type, identifier, in_scope, notes in assets:
            svc.add_asset(
                owner, program, asset_type=asset_type, identifier=identifier, in_scope=in_scope, notes=notes
            )
        svc.update_rules(
            owner, program, **RULES, eligibility="Anyone 18 or older, except employees and contractors."
        )
        svc.update_rewards(
            owner,
            program,
            currency=currency,
            reward_terms="Rewards are decided per report by severity and impact." if tiers else "",
            tiers={severity: (low * 100, high * 100) for severity, (low, high) in tiers.items()},
        )
        program.refresh_from_db()
        program = svc.publish(owner, program, expected_status="draft")
        self.reports(program, owner, index)
        if status in ("paused", "closed"):
            svc.change_status(owner, program, new_status=status, expected_status="published")
        self.created["programs"] += 1

    def reports(self, program, owner, index):
        """Seven reports per program, rotating through SCENARIOS so every status
        appears across the demo data."""
        asset = program.assets.filter(in_scope=True, is_retired=False).order_by("id").first()
        categories = list(VulnerabilityCategory.objects.filter(is_active=True))
        originals = []
        for step in range(7):
            number = index * 7 + step
            scenario = SCENARIOS[number % len(SCENARIOS)]
            if scenario[0] == "duplicate" and not originals:
                scenario = ("submitted",)
            researcher = self.researchers[number % len(self.researchers)]
            category = categories[number % len(categories)]
            title, severity = REPORT_TITLES[number % len(REPORT_TITLES)]
            data = {
                "title": title,
                "asset": asset,
                "affected_location": f"https://{asset.identifier.lstrip('*.')}/path/{number}",
                "category": category,
                "suggested_severity": severity,
                "summary": f"{title} on {asset.identifier}. Fictional demo finding.",
                "steps_to_reproduce": (
                    "1. Sign in with a test account.\n2. Open the affected page.\n3. Change the request."
                ),
                "expected_vs_actual": "Expected: the request is refused.\nActual: the request succeeds.",
                "impact": "An attacker could read or change data that belongs to another user.",
                "proof_of_concept": "GET /path HTTP/1.1\nHost: example\n\n(fictional request; no real data)",
                "remediation": "Check permissions on the server for every request.",
            }
            report = report_services.create_draft(researcher, program, data)
            self.created["reports"] += 1
            if scenario[0] == "draft":
                continue
            report = report_services.submit(researcher, report, data, declaration=True)
            originals.append(report)
            self.walk(report, owner, researcher, scenario, originals[0], severity)

    def walk(self, report, owner, researcher, scenario, original, severity):
        rs = report_services
        for status in scenario:
            if status == "submitted":
                continue
            if status == "reply":
                rs.add_message(researcher, report, body="Here is the extra detail you asked for.")
                report.refresh_from_db()
                continue
            if status == "reward":
                tier = report.program.reward_tiers.filter(severity=report.final_severity).first()
                if tier:
                    rs.record_reward(
                        owner,
                        report,
                        decision="awarded",
                        amount_minor=tier.min_amount_minor,
                        note="Thank you for the clear report.",
                    )
                else:
                    rs.record_reward(
                        owner, report, decision="not_eligible", note="This program has no reward range."
                    )
                continue
            if status == "dispute":
                rs.open_dispute(researcher, report, reason="I believe this is in scope and has real impact.")
                continue
            if status in ("resolve", "reopen"):
                dispute = rs.open_dispute_for(report)
                outcome = (
                    "The organization reviews it again."
                    if status == "reopen"
                    else "The original decision stands."
                )
                rs.resolve_dispute(self.admin, dispute, resolution=outcome, reopen=status == "reopen")
                report.refresh_from_db()
                continue
            if status == "accepted" and not report.final_severity:
                report = rs.set_severity(owner, report, severity=severity, reason="Confirmed impact.")
            reason = (
                "" if status in ("triaging", "needs_info", "accepted", "resolved", "closed") else DEMO_REASON
            )
            if status == "needs_info":
                rs.add_message(owner, report, body="Which account did you test with?")
                report.refresh_from_db()
            report = rs.change_status(
                owner,
                report,
                new_status=status,
                expected_status=report.status,
                reason=reason,
                duplicate_of=original if status == "duplicate" else None,
            )

    def practice_progress(self):
        """D7: demo practice progress, through the journey services only."""
        from journey import services as journey
        from journey.content import get_content
        from journey.models import JourneyProgress

        if not journey.is_enabled():
            return "Practice Journey is switched off (JOURNEY_ENABLED), so no practice progress was added."
        content = get_content()
        chapters = [chapter.published_cases for chapter in content.chapters if chapter.published_cases]
        if not chapters:
            return "No practice content is published yet, so no practice progress was added."
        amina, boris = self.researchers[0], self.researchers[1]
        plans = {
            # Amina: about halfway through the first chapter, with the next case started.
            amina: (list(chapters[0][: len(chapters[0]) // 2]), chapters[0][len(chapters[0]) // 2]),
            boris: (list(chapters[0]), None),
        }
        for user, (complete, started) in plans.items():
            if JourneyProgress.objects.filter(user=user).exists():
                continue
            for case in complete:
                journey.complete_case_version(user, case)
            if started is not None:
                wrong = {q.id: next(o.id for o in q.options if not o.correct) for q in started.questions}
                journey.check_answers(user, started, wrong)
            self.practice_records += JourneyProgress.objects.filter(user=user).count()
        return f"Practice Journey: {self.practice_records} demo practice record(s) created."

    def feedback_examples(self):
        """D8 demo data, through the feedback services only."""
        from feedback import services as feedback
        from feedback.models import ReasonTemplate, ThankYouNote
        from feedback.outcomes import STARTERS_BY_KEY
        from organizations.models import OrganizationMembership

        if not feedback.is_enabled():
            return (
                "Feedback features are switched off (FEEDBACK_ENABLED), "
                "so no demo templates or notes were added."
            )
        templates = notes = 0
        owners = OrganizationMembership.objects.filter(
            role=OrganizationMembership.Role.OWNER, user__email__endswith=f"@{DOMAIN}"
        ).select_related("organization", "user")
        for membership in owners:
            if ReasonTemplate.objects.filter(organization=membership.organization).exists():
                continue
            for key in ("needs-info-steps", "out-of-scope-asset"):
                status, title, body = STARTERS_BY_KEY[key]
                feedback.create_template(
                    membership.user, membership.organization, status=status, title=title, body=body
                )
                templates += 1
        thankable = (
            Report.objects.filter(
                status__in=feedback.THANKABLE, researcher__in=self.researchers, thank_you__isnull=True
            )
            .select_related("program__organization")
            .order_by("submitted_at")
        )
        if not ThankYouNote.objects.filter(report__researcher__in=self.researchers).exists():
            for report in thankable[:1]:
                owner = owners.filter(organization=report.program.organization).first()
                if owner is not None:
                    feedback.send_thanks(
                        owner.user,
                        report,
                        body="Thank you for the clear steps and the careful, limited proof. "
                        "It made this quick to fix.",
                    )
                    notes += 1
        return f"Feedback: {templates} demo coaching template(s) and {notes} thank-you note(s) created."

    def recognition_examples(self):
        """Phase 3 demo data, through the showcase services only: one awarded
        recognition and one nomination waiting for review. No showcase is ever
        created or published here: publishing is always the researcher's own
        choice."""
        from organizations.models import OrganizationMembership
        from showcase import services as showcase
        from showcase.models import RecognitionAward, RecognitionNomination

        if not showcase.is_enabled():
            return "Showcase features are switched off (SHOWCASE_ENABLED), so no demo recognition was added."
        awards = nominations = 0
        if not RecognitionAward.objects.filter(user__in=self.researchers).exists():
            showcase.award(
                self.admin,
                self.researchers[0],
                key="steady-learner",
                citation="Kept learning and steadily improved the clarity of their reports.",
            )
            awards += 1
        if not RecognitionNomination.objects.filter(researcher__in=self.researchers).exists():
            owners = OrganizationMembership.objects.filter(
                role=OrganizationMembership.Role.OWNER, user__email__endswith=f"@{DOMAIN}"
            ).select_related("user", "organization")
            reports = Report.objects.filter(
                researcher__in=self.researchers, status__in=("accepted", "resolved")
            ).select_related("program__organization", "researcher")
            for report in reports.order_by("submitted_at"):
                owner = owners.filter(organization=report.program.organization).first()
                if owner is not None and showcase.can_nominate(owner.user, report):
                    showcase.nominate(
                        owner.user,
                        report,
                        key="clear-communicator",
                        reason="Clear steps and careful, minimal evidence made this quick to reproduce.",
                    )
                    nominations += 1
                    break
        return f"Recognition: {awards} demo award(s) and {nominations} nomination(s) created."

    def report(self):
        made = ", ".join(f"{count} {what}" for what, count in self.created.items())
        self.stdout.write(self.style.SUCCESS(f"Demo data ready. Created: {made}."))
        if self.journey_note:
            self.stdout.write(self.journey_note)
        if self.feedback_note:
            self.stdout.write(self.feedback_note)
        if self.showcase_note:
            self.stdout.write(self.showcase_note)
        self.stdout.write(f"Accounts use the domain @{DOMAIN}:")
        self.stdout.write(f"  administrator: {ADMIN[0]}@{DOMAIN}")
        self.stdout.write(
            f"  organization owners: {', '.join(f'{login}@{DOMAIN}' for login, *_ in ORGANIZATIONS)}"
        )
        self.stdout.write(f"  researchers: {', '.join(f'{login}@{DOMAIN}' for login, _ in RESEARCHERS)}")
        if self.created["accounts"] or self.reset:
            who = "all demo accounts" if self.reset else "the accounts created now"
            self.stdout.write(self.style.WARNING(f"Password for {who} (local use only): {self.password}"))
        else:
            self.stdout.write(
                "No new accounts, so passwords were not changed. Use --reset-passwords to set a new one."
            )
