"""Services and the approved conditions C1-C6."""

import shutil
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.tests.helpers import make_user
from audit.models import AuditLog
from journey import services
from journey.content import clear_cache
from journey.models import JourneyPreference, JourneyProgress
from journey.throttle import allow_check

from .helpers import JourneyMixin, answers, copy_fixture, edit_json


class CheckAnswersTests(JourneyMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.alice = make_user()
        self.alpha = self.case("scope/alpha")

    def test_wrong_attempts_give_feedback_and_count_as_learning_statistic(self):
        result = services.check_answers(self.alice, self.alpha, answers(self.alpha, correct=False))
        self.assertFalse(result.all_correct)
        self.assertEqual(result.correct_count, 0)
        self.assertEqual(result.feedback[0].chosen.explanation, "Explanation for Wrong answer.")
        row = JourneyProgress.objects.get(user=self.alice)
        self.assertEqual((row.answer_checks, row.completed_at), (1, None))

    def test_unlimited_retries(self):
        """C4: many attempts never lock anyone out (the throttle is per minute and generous)."""
        for _ in range(60):
            result = services.check_answers(self.alice, self.alpha, answers(self.alpha, correct=False))
            self.assertFalse(result.throttled)
        result = services.check_answers(self.alice, self.alpha, answers(self.alpha))
        self.assertTrue(result.newly_completed)
        self.assertEqual(JourneyProgress.objects.get(user=self.alice).answer_checks, 61)

    def test_partial_answers_are_feedback_not_errors(self):
        result = services.check_answers(self.alice, self.alpha, {"q1": "right"})
        self.assertEqual([item.correct for item in result.feedback], [True, False])
        self.assertIsNone(result.feedback[1].chosen)

    def test_completion_is_recorded_once_and_never_rewritten(self):
        first = services.check_answers(self.alice, self.alpha, answers(self.alpha))
        self.assertTrue(first.newly_completed)
        row = JourneyProgress.objects.get(user=self.alice)
        completed_at, checks = row.completed_at, row.answer_checks
        again = services.check_answers(self.alice, self.alpha, answers(self.alpha, correct=False))
        again = services.check_answers(self.alice, self.alpha, answers(self.alpha))
        self.assertFalse(again.newly_completed)
        row.refresh_from_db()
        self.assertEqual((row.completed_at, row.answer_checks), (completed_at, checks))
        self.assertFalse(services.complete_case_version(self.alice, self.alpha))
        self.assertEqual(AuditLog.objects.filter(action=services.COMPLETED).count(), 1)

    def test_audit_never_contains_answers(self):
        services.check_answers(self.alice, self.alpha, answers(self.alpha))
        entry = AuditLog.objects.get(action=services.COMPLETED)
        self.assertEqual(entry.summary, "Practice case scope/alpha version 1 completed.")
        self.assertNotIn("right", entry.summary.lower())

    def test_new_milestones_are_reported(self):
        result = services.check_answers(self.alice, self.alpha, answers(self.alpha))
        self.assertEqual([s.milestone.key for s in result.new_milestones], ["stamp-alpha"])
        beta = self.case("scope/beta")
        result = services.check_answers(self.alice, beta, answers(beta))
        self.assertEqual({s.milestone.key for s in result.new_milestones}, {"stamp-beta", "seal-scope"})

    def test_administrators_and_switched_off_journey_are_refused(self):
        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password="x-Long-pass-123", display_name="Root"
        )
        with self.assertRaises(PermissionDenied):
            services.check_answers(admin, self.alpha, answers(self.alpha))
        with override_settings(JOURNEY_ENABLED=False), self.assertRaises(PermissionDenied):
            services.check_answers(self.alice, self.alpha, answers(self.alpha))
        self.assertFalse(JourneyProgress.objects.exists())


class ThrottleTests(JourneyMixin, TestCase):
    """C4: the anti-flood throttle is separate from learning statistics."""

    @override_settings(JOURNEY_CHECK_LIMIT=3)
    def test_flood_is_throttled_without_touching_progress(self):
        alice, alpha = make_user(), self.case("scope/alpha")
        for _ in range(3):
            self.assertFalse(services.check_answers(alice, alpha, answers(alpha, correct=False)).throttled)
        result = services.check_answers(alice, alpha, answers(alpha))
        self.assertTrue(result.throttled)
        row = JourneyProgress.objects.get(user=alice)
        self.assertEqual((row.answer_checks, row.completed_at), (3, None))

    @override_settings(JOURNEY_CHECK_LIMIT=2)
    def test_window_resets_and_users_are_separate(self):
        alice, bob = make_user(), make_user(email="bob@example.com", display_name="Bob")
        now = 1_000_000.0
        self.assertTrue(allow_check(alice, now))
        self.assertTrue(allow_check(alice, now))
        self.assertFalse(allow_check(alice, now))
        self.assertTrue(allow_check(bob, now))
        self.assertTrue(allow_check(alice, now + 60))


class SchemaTests(JourneyMixin, TestCase):
    def test_one_row_per_user_case_and_version(self):
        alice = make_user()
        JourneyProgress.objects.create(user=alice, case_key="scope/alpha", content_version=1)
        JourneyProgress.objects.create(user=alice, case_key="scope/alpha", content_version=2)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            JourneyProgress.objects.create(user=alice, case_key="scope/alpha", content_version=1)

    def test_constraints(self):
        alice = make_user()
        with transaction.atomic(), self.assertRaises(IntegrityError):
            JourneyProgress.objects.create(user=alice, case_key="scope/alpha", content_version=0)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            JourneyProgress.objects.create(user=alice, case_key="", content_version=1)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            JourneyPreference.objects.create(user=alice, celebration="loud")

    def test_users_with_progress_cannot_be_deleted_by_accident(self):
        """PROTECT: nothing cascades silently from the existing user table."""
        from django.db.models import ProtectedError

        alice = make_user()
        JourneyProgress.objects.create(user=alice, case_key="scope/alpha", content_version=1)
        with self.assertRaises(ProtectedError):
            alice.delete()


class VersionHistoryTests(JourneyMixin, TestCase):
    """C1: a new case version never invalidates earlier completions."""

    def setUp(self):
        self.root = copy_fixture()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.content_dir = self.root
        super().setUp()
        self.alice = make_user()

    def bump_alpha(self):
        edit_json(
            self.root / "cases" / "scope" / "alpha.json", lambda d: d.update(version=2, takeaway="Updated.")
        )
        clear_cache()

    def test_completed_older_version_keeps_milestones_and_shows_updated(self):
        alpha = self.case("scope/alpha")
        services.check_answers(self.alice, alpha, answers(alpha))
        self.bump_alpha()
        states = services.case_states(self.alice)
        self.assertEqual(states["scope/alpha"].status, "updated")
        self.assertIn("stamp-alpha", services.earned_keys(self.alice))

    def test_completing_new_version_adds_a_row(self):
        alpha = self.case("scope/alpha")
        services.check_answers(self.alice, alpha, answers(alpha))
        old = JourneyProgress.objects.get(user=self.alice)
        self.bump_alpha()
        alpha2 = self.case("scope/alpha")
        services.check_answers(self.alice, alpha2, answers(alpha2))
        rows = JourneyProgress.objects.filter(user=self.alice).order_by("content_version")
        self.assertEqual([r.content_version for r in rows], [1, 2])
        self.assertEqual(rows[0].completed_at, old.completed_at)
        self.assertEqual(services.case_states(self.alice)["scope/alpha"].status, "completed")


class MilestoneRetirementTests(JourneyMixin, TestCase):
    """C3: retiring a milestone never removes one already earned."""

    def setUp(self):
        self.root = copy_fixture()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.content_dir = self.root
        super().setUp()

    def retire_stamp_alpha(self, day):
        edit_json(
            self.root / "milestones.json",
            lambda d: d["milestones"][0].update(status="retired", retired_on=day.isoformat()),
        )
        clear_cache()

    def test_earned_before_retirement_stays_visible_and_earned(self):
        alice = make_user()
        alpha = self.case("scope/alpha")
        services.check_answers(alice, alpha, answers(alpha))
        self.retire_stamp_alpha(timezone.localdate())
        states = {s.milestone.key: s for s in services.milestone_states(alice)}
        self.assertTrue(states["stamp-alpha"].earned)

    def test_nobody_earns_a_retired_milestone_afterwards(self):
        bob = make_user(email="bob@example.com", display_name="Bob")
        self.retire_stamp_alpha(timezone.localdate() - timedelta(days=1))
        alpha = self.case("scope/alpha")
        services.check_answers(bob, alpha, answers(alpha))
        self.assertNotIn("stamp-alpha", {s.milestone.key for s in services.milestone_states(bob)})
        with self.assertRaises(ValidationError):
            services.pin(bob, "stamp-alpha")


class PreferenceAndResetTests(JourneyMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.alice = make_user()
        self.bob = make_user(email="bob@example.com", display_name="Bob")

    def test_defaults_store_nothing(self):
        _, changed = services.set_preferences(self.alice, hidden=False, celebration="full")
        self.assertFalse(changed)
        self.assertFalse(JourneyPreference.objects.exists())

    def test_hide_and_celebration_are_saved_and_audited(self):
        services.set_preferences(self.alice, hidden=True, celebration="off")
        preference = JourneyPreference.objects.get(user=self.alice)
        self.assertEqual((preference.hidden, preference.celebration), (True, "off"))
        self.assertFalse(services.is_visible(self.alice))
        self.assertTrue(services.can_use(self.alice))
        self.assertEqual(AuditLog.objects.filter(action=services.PREFERENCES).count(), 1)

    def test_pins_up_to_three_known_milestones(self):
        for key in ("stamp-alpha", "stamp-beta", "seal-scope"):
            services.pin(self.alice, key)
        with self.assertRaisesMessage(ValidationError, "up to 3"):
            services.pin(self.alice, "seal-all")
        with self.assertRaises(ValidationError):
            services.pin(self.alice, "no-such-milestone")
        services.unpin(self.alice, "stamp-beta")
        services.pin(self.alice, "seal-all")
        self.assertEqual(services.preferences(self.alice).pinned, ["stamp-alpha", "seal-scope", "seal-all"])
        self.assertEqual(
            [s.milestone.key for s in services.overview(self.alice).pinned],
            ["stamp-alpha", "seal-scope", "seal-all"],
        )

    def test_reset_deletes_only_the_callers_progress(self):
        alpha = self.case("scope/alpha")
        services.check_answers(self.alice, alpha, answers(alpha))
        services.check_answers(self.bob, alpha, answers(alpha))
        services.set_preferences(self.alice, hidden=False, celebration="reduced")
        deleted = services.reset_practice(self.alice)
        self.assertEqual(deleted, 1)
        self.assertFalse(JourneyProgress.objects.filter(user=self.alice).exists())
        self.assertTrue(JourneyProgress.objects.filter(user=self.bob).exists())
        self.assertEqual(services.preferences(self.alice).celebration, "reduced")  # settings kept
        self.assertEqual(services.earned_keys(self.alice), set())
        self.assertEqual(AuditLog.objects.filter(action=services.RESET, actor=self.alice).count(), 1)
        # Audit history of the completion itself is append-only and stays.
        self.assertEqual(AuditLog.objects.filter(action=services.COMPLETED, actor=self.alice).count(), 1)
        self.assertEqual(services.history(self.alice)[0][1], "reset")

    def test_overview_next_case_and_percent(self):
        overview = services.overview(self.alice)
        self.assertEqual((overview.done, overview.total, overview.next_case.case.key), (0, 3, "scope/alpha"))
        beta = self.case("scope/beta")
        services.check_answers(self.alice, beta, answers(beta, correct=False))
        overview = services.overview(self.alice)
        self.assertEqual(overview.next_case.case.key, "scope/beta")  # in progress first
        services.check_answers(self.alice, beta, answers(beta))
        self.assertEqual(services.overview(self.alice).percent, 33)


class MetricsTests(JourneyMixin, TestCase):
    def test_aggregate_counts_only(self):
        alice, bob = make_user(), make_user(email="bob@example.com", display_name="Bob")
        alpha = self.case("scope/alpha")
        services.check_answers(alice, alpha, answers(alpha))
        services.check_answers(bob, alpha, answers(alpha, correct=False))
        metrics = services.aggregate_metrics()
        self.assertEqual((metrics["participants"], metrics["completers"], metrics["completions"]), (2, 1, 1))
        row = next(r for r in metrics["cases"] if r["case"].key == "scope/alpha")
        self.assertEqual((row["started"], row["completed"]), (2, 1))
        self.assertNotIn("alice", repr(metrics).lower())


@override_settings(DEBUG=True)
class SeedDemoPracticeTests(JourneyMixin, TestCase):
    """D7: demo practice progress, additive and only for demo researchers."""

    def run_seed(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("seed_demo", stdout=out)
        return out.getvalue()

    def test_seed_adds_progress_once(self):
        text = self.run_seed()
        self.assertIn("Practice Journey: 4 demo practice record(s) created.", text)
        amina = get_user_model().objects.get(email="amina@demo.example")
        boris = get_user_model().objects.get(email="boris@demo.example")
        self.assertEqual(services.overview(amina).done, 1)  # fixture chapter 1 has two cases
        self.assertEqual(services.case_states(amina)["scope/beta"].status, "started")
        self.assertEqual(services.overview(boris).done, 2)
        self.assertIn("seal-scope", services.earned_keys(boris))
        before = list(JourneyProgress.objects.values_list("id", "completed_at", "answer_checks"))
        self.assertIn("0 demo practice record(s)", self.run_seed())
        self.assertEqual(
            list(JourneyProgress.objects.values_list("id", "completed_at", "answer_checks")), before
        )
        self.assertFalse(JourneyProgress.objects.exclude(user__email__endswith="@demo.example").exists())

    def test_switched_off_adds_nothing(self):
        with override_settings(JOURNEY_ENABLED=False):
            self.assertIn("switched off", self.run_seed())
        self.assertFalse(JourneyProgress.objects.exists())
