"""seed_demo: development-only, additive, idempotent, and uses the real services."""

import re
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from accounts.tests.helpers import make_user
from audit.models import AuditLog
from organizations.models import Organization
from organizations.services import create_organization
from programs.models import Program, ProgramRevision
from reports.models import Report, ReportStatus


def run(*args):
    out = StringIO()
    call_command("seed_demo", *args, stdout=out)
    text = out.getvalue()
    match = re.search(r"\(local use only\): (\S+)", text)
    return text, match.group(1) if match else None


@override_settings(DEBUG=True)
class SeedDemoTests(TestCase):
    def test_refuses_without_debug(self):
        with (
            override_settings(DEBUG=False),
            self.assertRaisesMessage(CommandError, "only runs with DEBUG on"),
        ):
            call_command("seed_demo", stdout=StringIO())
        self.assertFalse(get_user_model().objects.exists())

    def test_creates_everything_through_services(self):
        text, password = run()
        User = get_user_model()
        self.assertEqual(User.objects.filter(email__endswith="@demo.example").count(), 13)
        admin = User.objects.get(email="admin@demo.example")
        self.assertTrue(admin.is_staff and admin.is_superuser)
        self.assertEqual(Organization.objects.count(), 4)
        statuses = dict(Program.objects.values_list("title", "status"))
        self.assertEqual(len(statuses), 6)
        self.assertEqual(
            sorted(statuses.values()),
            ["closed", "paused", "published", "published", "published", "published"],
        )
        self.assertEqual(ProgramRevision.objects.count(), 6)
        self.assertTrue(AuditLog.objects.filter(action="program.published").count() == 6)
        self.assertTrue(all(user.check_password(password) for user in User.objects.all()))
        self.assertIn("Created: 13 accounts, 4 organizations, 6 programs, 42 reports.", text)

    def test_amounts_and_currencies(self):
        run()
        wallet = Program.objects.get(title="Kribi Pay Wallet")
        self.assertEqual(wallet.reward_currency, "XAF")
        critical = wallet.reward_tiers.get(severity="critical")
        self.assertEqual((critical.min_amount_minor, critical.max_amount_minor), (75_000_000, 200_000_000))
        self.assertFalse(Program.objects.get(title="Mungo Cloud Platform").reward_tiers.exists())

    def test_rerun_adds_nothing_and_keeps_passwords(self):
        _, password = run()
        text, second = run()
        self.assertIsNone(second)
        self.assertIn("Created: 0 accounts, 0 organizations, 0 programs, 0 reports.", text)
        self.assertEqual(Program.objects.count(), 6)
        self.assertTrue(get_user_model().objects.get(email="amina@demo.example").check_password(password))

    def test_reset_passwords(self):
        run()
        _, new = run("--reset-passwords")
        self.assertTrue(get_user_model().objects.get(email="amina@demo.example").check_password(new))

    def test_existing_data_untouched(self):
        owner = make_user(email="real@example.com", display_name="Real")
        org = create_organization(owner, name="ACME", description="Real org")
        before = (owner.password, org.name, org.description)
        run()
        owner.refresh_from_db()
        org.refresh_from_db()
        self.assertEqual((owner.password, org.name, org.description), before)
        self.assertEqual(Organization.objects.count(), 5)

    def test_refuses_to_take_over_a_real_organization(self):
        owner = make_user(email="real@example.com", display_name="Real")
        create_organization(owner, name="Kribi Pay", description="Someone else's")
        with self.assertRaisesMessage(CommandError, "is not a demo one"):
            run()
        self.assertFalse(
            get_user_model().objects.filter(email__endswith="@demo.example").exists()
        )  # rolled back

    def test_reports_cover_every_status(self):
        run()
        statuses = set(Report.objects.values_list("status", flat=True))
        self.assertEqual(statuses, set(ReportStatus.values))
        references = list(Report.objects.submitted().values_list("reference", flat=True))
        self.assertEqual(len(references), len(set(references)))
        self.assertTrue(all(ref.startswith("BB-") for ref in references))
        self.assertFalse(Report.objects.filter(status="draft", reference__isnull=False).exists())
        # Reports to paused and closed programs were submitted while they were published.
        self.assertTrue(Report.objects.filter(program__status="closed").exists())
        self.assertEqual(
            AuditLog.objects.filter(action="report.submitted").count(), Report.objects.submitted().count()
        )

    def test_reports_added_to_published_programs_from_an_earlier_run(self):
        run()
        Report.objects.filter(status="draft").delete()  # only drafts can be deleted
        before = Report.objects.count()
        run()
        self.assertEqual(Report.objects.count(), before)  # programs already have reports

    def test_earlier_run_programs_without_reports_get_them(self):
        """A database seeded before reports existed: its published demo program
        gets reports on the next run."""
        from programs import services as program_services
        from programs.tests.helpers import make_asset
        from reports.models import Report as R

        owner = make_user(email="owner.saas@demo.example", display_name="Mungo owner")
        create_organization(owner, name="Mungo Cloud", description="Demo")
        program = program_services.create_program(
            owner, title="Mungo Cloud Platform", summary="s", description="d"
        )
        make_asset(owner, program, identifier="app.saas.example")
        program_services.update_rules(owner, program, exclusions="x", testing_rules="y")
        program.refresh_from_db()
        program_services.publish(owner, program, expected_status="draft")
        run()
        self.assertEqual(R.objects.filter(program=program).count(), 7)

    def test_rewards_and_disputes_seeded(self):
        from reports.models import Dispute, RewardDecision

        run()
        self.assertTrue(RewardDecision.objects.filter(decision="awarded").exists())
        self.assertTrue(Dispute.objects.filter(status="open").exists())
        self.assertTrue(Dispute.objects.filter(status="resolved", reopened=True).exists())
        self.assertTrue(Dispute.objects.filter(status="resolved", reopened=False).exists())
