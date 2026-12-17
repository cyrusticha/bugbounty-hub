"""Rewards (FR-REWARD-01) and disputes (FR-DISPUTE-01/02), through services,
the database and the pages."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase
from django.urls import reverse

from accounts.tests.helpers import PASSWORD
from audit.models import AuditLog
from programs import services as program_services
from reports import services
from reports.models import Dispute, Message, RewardDecision

from .helpers import World, move, submitted_report


def sql(statement, params):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


class Base(TestCase):
    def setUp(self):
        self.w = World()
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.report = submitted_report(self.w.alice, self.w.program)

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client


class RewardServiceTests(Base):
    def test_only_accepted_or_resolved(self):
        for path in ([], ["triaging"], ["rejected"]):
            report = move(self.w.owner, submitted_report(self.w.bob, self.w.program), *path, reason="r")
            with self.subTest(path=path), self.assertRaisesMessage(ValidationError, "Accepted or Resolved"):
                services.record_reward(self.w.owner, report, decision="awarded", amount_minor=100)
        for path in (["accepted"], ["accepted", "resolved"]):
            report = move(self.w.owner, submitted_report(self.w.bob, self.w.program), *path)
            with self.subTest(path=path):
                self.assertEqual(
                    services.record_reward(self.w.owner, report, decision="not_eligible").decision,
                    "not_eligible",
                )

    def test_award_rules_and_edit_until_closed(self):
        report = move(self.w.owner, self.report, "accepted")
        for amount in (None, 0, -5):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                services.record_reward(self.w.owner, report, decision="awarded", amount_minor=amount)
        with self.assertRaises(ValidationError):
            services.record_reward(self.w.owner, report, decision="maybe")
        reward = services.record_reward(
            self.w.owner, report, decision="awarded", amount_minor=50_000, note=" Thanks "
        )
        self.assertEqual((reward.amount_minor, reward.currency, reward.note), (50_000, "USD", "Thanks"))
        reward = services.record_reward(self.w.owner, report, decision="not_eligible")
        self.assertEqual((reward.amount_minor, reward.currency), (None, ""))
        summaries = list(
            AuditLog.objects.filter(action="report.reward_recorded")
            .order_by("id")
            .values_list("summary", flat=True)
        )
        self.assertEqual(
            summaries,
            [
                "Reward decision: Awarded 500.00 USD",
                "Reward decision changed from Awarded 500.00 USD to Not eligible",
            ],
        )
        closed = move(self.w.owner, report, "resolved", "closed")
        with self.assertRaises(ValidationError):
            services.record_reward(self.w.owner, closed, decision="awarded", amount_minor=100)
        self.assertEqual(RewardDecision.objects.count(), 1)

    def test_xaf_whole_units(self):
        program_services.change_status(
            self.w.owner, self.w.program, new_status="paused", expected_status="published"
        )
        program_services.update_rewards(
            self.w.owner, self.w.program, currency="XAF", reward_terms="", tiers={}
        )
        report = move(self.w.owner, self.report, "accepted")
        with self.assertRaises(ValidationError):
            services.record_reward(self.w.owner, report, decision="awarded", amount_minor=150)
        reward = services.record_reward(self.w.owner, report, decision="awarded", amount_minor=500_000)
        self.assertEqual(reward.currency, "XAF")

    def test_only_owner(self):
        report = move(self.w.owner, self.report, "accepted")
        for user in (self.w.alice, self.w.other_owner, self.admin):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.record_reward(user, report, decision="not_eligible")

    def test_database_rules(self):
        report = move(self.w.owner, self.report, "accepted")
        reward = services.record_reward(self.w.owner, report, decision="awarded", amount_minor=100)
        for statement, params in (
            ("UPDATE reports_rewarddecision SET amount_minor = 0 WHERE id = %s", [reward.pk]),
            ("UPDATE reports_rewarddecision SET amount_minor = 12.5 WHERE id = %s", [reward.pk]),
            ("UPDATE reports_rewarddecision SET decision = 'not_eligible' WHERE id = %s", [reward.pk]),
            (
                "UPDATE reports_rewarddecision SET currency = 'XAF', amount_minor = 150 WHERE id = %s",
                [reward.pk],
            ),
        ):
            with self.subTest(statement=statement), self.assertRaises(IntegrityError):
                sql(statement, params)
        with self.assertRaisesMessage(IntegrityError, "cannot be deleted"):
            sql("DELETE FROM reports_rewarddecision WHERE id = %s", [reward.pk])
        move(self.w.owner, report, "resolved", "closed")
        with self.assertRaisesMessage(IntegrityError, "once the report is closed"):
            sql("UPDATE reports_rewarddecision SET note = 'x' WHERE id = %s", [reward.pk])


class DisputeServiceTests(Base):
    def test_who_and_when(self):
        with self.assertRaisesMessage(ValidationError, "Only outcome decisions"):
            services.open_dispute(self.w.alice, self.report, reason="Why?")
        rejected = move(self.w.owner, self.report, "rejected", reason="Not valid.")
        for user in (self.w.bob, self.w.owner, self.admin):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.open_dispute(user, rejected, reason="Why?")
        with self.assertRaises(ValidationError):
            services.open_dispute(self.w.alice, rejected, reason="  ")
        dispute = services.open_dispute(self.w.alice, rejected, reason="It is valid.")
        self.assertTrue(dispute.is_open)
        self.assertFalse(services.can_dispute(self.w.alice, rejected))
        with self.assertRaisesMessage(ValidationError, "already has an open dispute"):
            services.open_dispute(self.w.alice, rejected, reason="Again")
        self.assertTrue(AuditLog.objects.filter(action="report.dispute_opened").exists())

    def test_resolve_without_reopen(self):
        closed = move(self.w.owner, self.report, "rejected", "closed", reason="Not valid.")
        dispute = services.open_dispute(self.w.alice, closed, reason="Please review.")
        for user in (self.w.alice, self.w.owner):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.resolve_dispute(user, dispute, resolution="x")
        with self.assertRaises(ValidationError):
            services.resolve_dispute(self.admin, dispute, resolution=" ")
        resolved = services.resolve_dispute(self.admin, dispute, resolution="Decision stands.")
        self.assertEqual(
            (resolved.status, resolved.resolved_by, resolved.reopened), ("resolved", self.admin, False)
        )
        closed.refresh_from_db()
        self.assertEqual(closed.status, "closed")
        with self.assertRaisesMessage(ValidationError, "already resolved"):
            services.resolve_dispute(self.admin, dispute, resolution="Again")
        self.assertTrue(services.can_dispute(self.w.alice, closed))  # a new dispute is possible later

    def test_reopen_closed_duplicate(self):
        original = submitted_report(self.w.bob, self.w.program)
        dup = move(self.w.owner, self.report, "duplicate", reason="Same.", duplicate_of=original)
        dup = move(self.w.owner, dup, "closed")
        dispute = services.open_dispute(self.w.alice, dup, reason="Different bug.")
        services.resolve_dispute(self.admin, dispute, resolution="Reopened.", reopen=True)
        dup.refresh_from_db()
        self.assertEqual((dup.status, dup.duplicate_of), ("triaging", None))
        change = dup.status_changes.last()
        self.assertEqual(
            (change.actor, change.from_status, change.to_status), (self.admin, "closed", "triaging")
        )
        self.assertEqual(
            AuditLog.objects.filter(action="dispute.resolved").get().summary,
            "Dispute resolved; report reopened",
        )

    def test_admin_actions_do_not_count_as_first_response(self):
        rejected = move(self.w.owner, self.report, "rejected", reason="No.")
        first = rejected.first_response_at
        dispute = services.open_dispute(self.w.alice, rejected, reason="Please.")
        services.add_message(self.admin, rejected, body="Looking into it.")
        services.resolve_dispute(self.admin, dispute, resolution="Reopened.", reopen=True)
        rejected.refresh_from_db()
        self.assertEqual(rejected.first_response_at, first)

    def test_admin_messages_only_during_open_dispute(self):
        with self.assertRaises(PermissionDenied):
            services.add_message(self.admin, self.report, body="Hello")
        closed = move(self.w.owner, self.report, "rejected", "closed", reason="No.")
        dispute = services.open_dispute(self.w.alice, closed, reason="Please.")
        message = services.add_message(self.admin, closed, body="Both sides: please clarify.")
        self.assertEqual(message.visibility, "public")
        with self.assertRaises(PermissionDenied):
            services.add_message(self.admin, closed, body="secret", visibility="internal")
        with self.assertRaisesMessage(ValidationError, "read-only"):
            services.add_message(self.w.alice, closed, body="Me too")
        services.resolve_dispute(self.admin, dispute, resolution="Stands.")
        with self.assertRaises(PermissionDenied):
            services.add_message(self.admin, closed, body="After")

    def test_database_rules(self):
        rejected = move(self.w.owner, self.report, "rejected", reason="No.")
        dispute = services.open_dispute(self.w.alice, rejected, reason="Please.")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Dispute.objects.create(report=rejected, raised_by=self.w.alice, reason="Second open one")
        with self.assertRaises(IntegrityError):
            sql("UPDATE reports_dispute SET status = 'resolved' WHERE id = %s", [dispute.pk])  # no resolution
        with self.assertRaisesMessage(IntegrityError, "cannot be deleted"):
            sql("DELETE FROM reports_dispute WHERE id = %s", [dispute.pk])
        with self.assertRaisesMessage(IntegrityError, "cannot be changed"):
            sql("UPDATE reports_dispute SET reason = 'edited' WHERE id = %s", [dispute.pk])
        services.resolve_dispute(self.admin, dispute, resolution="Stands.")
        with self.assertRaisesMessage(IntegrityError, "cannot be changed"):
            sql("UPDATE reports_dispute SET resolution = 'edited' WHERE id = %s", [dispute.pk])


class PageTests(Base):
    def test_reward_through_triage_page(self):
        report = move(self.w.owner, self.report, "accepted")
        owner = self.client_for(self.w.owner)
        url = reverse("reports:triage_detail", args=[report.reference])
        self.assertContains(owner.get(url), "Reward decision")
        refused = owner.post(url, {"form": "reward", "decision": "awarded", "amount": ""})
        self.assertContains(refused, "Enter the awarded amount.")
        owner.post(url, {"form": "reward", "decision": "awarded", "amount": "750.25", "note": "Nice"})
        self.assertEqual(RewardDecision.objects.get().amount_minor, 75_025)
        self.assertContains(owner.get(url), 'value="750.25"')
        page = self.client_for(self.w.alice).get(reverse("reports:detail", args=[report.reference]))
        self.assertContains(page, "Awarded 750.25 USD")

    def test_dispute_flow_through_pages(self):
        rejected = move(self.w.owner, self.report, "rejected", reason="No.")
        alice = self.client_for(self.w.alice)
        detail = reverse("reports:detail", args=[rejected.reference])
        self.assertContains(alice.get(detail), "Dispute this outcome")
        dispute_url = reverse("reports:dispute", args=[rejected.reference])
        self.assertContains(alice.post(dispute_url, {"reason": ""}), "This field is required")
        alice.post(dispute_url, {"reason": "It is valid."})
        dispute = Dispute.objects.get()
        self.assertNotContains(alice.get(detail), dispute_url)
        self.assertContains(alice.post(dispute_url, {"reason": "Again"}), "already has an open dispute")

        admin = self.client_for(self.admin)
        self.assertContains(admin.get(reverse("reports:admin_disputes")), rejected.reference)
        services.add_message(self.w.owner, rejected, body="OWNER-NOTE", visibility="internal")
        admin_url = reverse("reports:admin_dispute", args=[dispute.pk])
        page = admin.get(admin_url)
        self.assertContains(page, "OWNER-NOTE")  # administrators see internal notes
        self.assertEqual(AuditLog.objects.filter(action="report.viewed_by_admin").count(), 1)
        admin.post(admin_url, {"form": "message", "body": "To both sides."})
        self.assertTrue(Message.objects.filter(author=self.admin).exists())
        self.assertContains(
            admin.post(admin_url, {"form": "resolve", "resolution": ""}), "This field is required"
        )
        admin.post(admin_url, {"form": "resolve", "resolution": "Reopening.", "reopen": "on"})
        rejected.refresh_from_db()
        self.assertEqual(rejected.status, "triaging")
        self.assertContains(admin.post(admin_url, {"form": "bogus"}, follow=True), "Unknown action.")
        page = alice.get(detail)
        self.assertContains(page, "Reopening.")
        self.assertNotContains(page, "OWNER-NOTE")

    def test_permissions(self):
        rejected = move(self.w.owner, self.report, "rejected", reason="No.")
        dispute = services.open_dispute(self.w.alice, rejected, reason="Please.")
        urls = [reverse("reports:admin_disputes"), reverse("reports:admin_dispute", args=[dispute.pk])]
        for user in (self.w.alice, self.w.owner, self.w.bob):
            for url in urls:
                with self.subTest(user=user, url=url):
                    self.assertEqual(self.client_for(user).get(url).status_code, 403)
        for url in urls:
            self.assertRedirects(
                Client().get(url), f"{reverse('accounts:login')}?next={url}", fetch_redirect_response=False
            )
        bob = self.client_for(self.w.bob)
        self.assertEqual(bob.get(reverse("reports:dispute", args=[rejected.reference])).status_code, 404)
        self.assertEqual(
            self.client_for(self.admin).get(reverse("reports:admin_dispute", args=[9999])).status_code, 404
        )
        self.assertEqual(AuditLog.objects.filter(action="report.viewed_by_admin").count(), 0)


class ValidationEdgeTests(Base):
    def test_xaf_reward_form_refuses_fractions(self):
        from reports.forms import RewardForm

        form = RewardForm({"decision": "awarded", "amount": "10.50"}, currency="XAF")
        self.assertFalse(form.is_valid())
        self.assertIn("XAF amounts must be whole numbers.", form.errors["amount"])
        self.assertTrue(RewardForm({"decision": "awarded", "amount": "1500"}, currency="XAF").is_valid())

    def test_length_limits(self):
        report = move(self.w.owner, self.report, "accepted")
        with self.assertRaises(ValidationError):
            services.record_reward(self.w.owner, report, decision="not_eligible", note="x" * 2001)
        rejected = move(self.w.owner, submitted_report(self.w.bob, self.w.program), "rejected", reason="No.")
        with self.assertRaises(ValidationError):
            services.open_dispute(self.w.bob, rejected, reason="x" * 5001)
        dispute = services.open_dispute(self.w.bob, rejected, reason="Please.")
        with self.assertRaises(ValidationError):
            services.resolve_dispute(self.admin, dispute, resolution="x" * 5001)
