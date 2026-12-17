"""The report workflow service (sections 1.6-1.8 and 2.6)."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from accounts.tests.helpers import PASSWORD
from audit.models import AuditLog
from organizations.models import Organization
from programs import services as program_services
from programs.models import Program, ScopeAsset, VulnerabilityCategory
from programs.tests.helpers import make_asset
from reports import services
from reports.models import OUTCOME_STATUSES, Message, Report, ReportStatus, StatusChange

from .helpers import World, move, published_program, report_data, submitted_report

S = ReportStatus


class Base(TestCase):
    def setUp(self):
        self.w = World()
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )


class DraftTests(Base):
    def test_empty_draft_allowed(self):
        draft = services.create_draft(self.w.alice, self.w.program, {})
        self.assertEqual(
            (draft.status, draft.reference, draft.display_title), ("draft", None, "Untitled draft")
        )
        self.assertFalse(AuditLog.objects.filter(action__startswith="report.").exists())

    def test_who_may_report(self):
        cases = {
            "own organization": (self.w.owner, "own organization"),
            "administrator": (self.admin, "Administrators cannot"),
        }
        for name, (user, message) in cases.items():
            with self.subTest(name), self.assertRaisesMessage(ValidationError, message):
                services.create_draft(user, self.w.program, {})
        self.assertEqual(Report.objects.count(), 0)

    def test_program_must_accept_reports(self):
        program_services.change_status(
            self.w.owner, self.w.program, new_status="paused", expected_status="published"
        )
        with self.assertRaisesMessage(ValidationError, "not accepting reports"):
            services.create_draft(self.w.alice, self.w.program, {})
        Program.objects.filter(pk=self.w.other_program.pk).update(is_suspended=True)
        with self.assertRaisesMessage(ValidationError, "not accepting reports"):
            services.create_draft(self.w.alice, self.w.other_program, {})
        Program.objects.filter(pk=self.w.other_program.pk).update(is_suspended=False)
        Organization.objects.filter(pk=self.w.other_org.pk).update(is_suspended=True)
        with self.assertRaisesMessage(ValidationError, "not accepting reports"):
            services.create_draft(self.w.alice, self.w.other_program, {})

    def test_asset_and_category_must_be_valid(self):
        foreign = self.w.other_program.assets.get()
        out = make_asset(self.w.owner, self.w.program, identifier="out.example", in_scope=False)
        inactive = VulnerabilityCategory.objects.first()
        VulnerabilityCategory.objects.filter(pk=inactive.pk).update(is_active=False)
        for field, value in (("asset", foreign), ("asset", out), ("category", inactive)):
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError) as caught:
                services.create_draft(self.w.alice, self.w.program, {field: value})
            self.assertIn(field, caught.exception.message_dict)

    def test_only_author_edits_or_deletes(self):
        draft = services.create_draft(self.w.alice, self.w.program, {"title": "Mine"})
        for user in (self.w.bob, self.w.owner):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.save_draft(user, draft, {"title": "Hijack"})
            with self.assertRaises(PermissionDenied):
                services.delete_draft(user, draft)
        services.save_draft(self.w.alice, draft, {"title": "  Updated  "})
        draft.refresh_from_db()
        self.assertEqual(draft.title, "Updated")
        services.delete_draft(self.w.alice, draft)
        self.assertFalse(Report.objects.exists())

    def test_submitted_report_cannot_be_edited_or_deleted(self):
        report = submitted_report(self.w.alice, self.w.program)
        with self.assertRaisesMessage(ValidationError, "cannot be edited"):
            services.save_draft(self.w.alice, report, {"title": "x"})
        with self.assertRaisesMessage(ValidationError, "Only drafts"):
            services.delete_draft(self.w.alice, report)


class SubmitTests(Base):
    def test_submit_records_everything(self):
        data = report_data(self.w.program)
        draft = services.create_draft(self.w.alice, self.w.program, data)
        report = services.submit(self.w.alice, draft, data, declaration=True)
        asset = data["asset"]
        self.assertRegex(report.reference, r"^BB-\d{4}-00001$")
        self.assertEqual(report.status, S.SUBMITTED)
        self.assertEqual(
            (report.asset_identifier_snapshot, report.asset_type_snapshot, report.asset_in_scope_snapshot),
            (asset.identifier, asset.asset_type, True),
        )
        self.assertEqual(report.program_revision.number, self.w.program.current_revision)
        self.assertIsNotNone(report.rules_acknowledged_at)
        change = report.status_changes.get()
        self.assertEqual(
            (change.from_status, change.to_status, change.actor), ("draft", "submitted", self.w.alice)
        )
        self.assertEqual(
            AuditLog.objects.filter(action="report.submitted", target_id=str(report.pk)).count(), 1
        )

    def test_references_are_sequential(self):
        first = submitted_report(self.w.alice, self.w.program)
        second = submitted_report(self.w.bob, self.w.other_program)
        self.assertEqual(int(second.reference[-5:]), int(first.reference[-5:]) + 1)

    def test_missing_fields_and_declaration(self):
        draft = services.create_draft(self.w.alice, self.w.program, {"title": "Only a title"})
        with self.assertRaises(ValidationError) as caught:
            services.submit(self.w.alice, draft, {"title": "Only a title"}, declaration=False)
        errors = caught.exception.message_dict
        for field in (
            "asset",
            "category",
            "suggested_severity",
            "summary",
            "proof_of_concept",
            "declaration",
        ):
            self.assertIn(field, errors)
        self.assertNotIn("remediation", errors)
        draft.refresh_from_db()
        self.assertTrue(draft.is_draft)
        self.assertIsNone(draft.reference)

    def test_program_paused_after_draft(self):
        data = report_data(self.w.program)
        draft = services.create_draft(self.w.alice, self.w.program, data)
        program_services.change_status(
            self.w.owner, self.w.program, new_status="paused", expected_status="published"
        )
        with self.assertRaisesMessage(ValidationError, "not accepting reports"):
            services.submit(self.w.alice, draft, data, declaration=True)

    def test_asset_retired_after_draft(self):
        data = report_data(self.w.program)
        draft = services.create_draft(self.w.alice, self.w.program, data)
        make_asset(self.w.owner, self.w.program, identifier="spare.example")
        program_services.retire_asset(self.w.owner, data["asset"])
        with self.assertRaises(ValidationError) as caught:
            services.submit(self.w.alice, draft, data, declaration=True)
        self.assertIn("asset", caught.exception.message_dict)

    def test_snapshot_survives_later_asset_changes(self):
        """FR-REPORT-12 and FR-PROG-14."""
        report = submitted_report(self.w.alice, self.w.program)
        asset = report.asset
        self.assertTrue(program_services.asset_is_referenced(asset))
        with self.assertRaisesMessage(ValidationError, "type and identifier cannot change"):
            program_services.update_asset(
                self.w.owner, asset, asset_type="url", identifier="new.example", in_scope=True
            )
        program_services.update_asset(
            self.w.owner,
            asset,
            asset_type=asset.asset_type,
            identifier=asset.identifier,
            in_scope=True,
            notes="New",
        )
        make_asset(self.w.owner, self.w.program, identifier="spare.example")
        program_services.retire_asset(self.w.owner, asset)
        report.refresh_from_db()
        self.assertEqual(
            (report.asset_identifier_snapshot, report.asset_notes_snapshot), ("app.acme.example", "")
        )
        self.assertEqual(report.program_revision.number, 1)

    def test_draft_asset_blocks_draft_program_deletion(self):
        program = published_program(self.w.owner, title="Second")
        services.create_draft(self.w.alice, program, report_data(program))
        self.assertTrue(program_services.asset_is_referenced(program.assets.get()))

    def test_only_author_submits(self):
        data = report_data(self.w.program)
        draft = services.create_draft(self.w.alice, self.w.program, data)
        with self.assertRaises(PermissionDenied):
            services.submit(self.w.bob, draft, data, declaration=True)

    def test_cannot_submit_twice(self):
        report = submitted_report(self.w.alice, self.w.program)
        with self.assertRaisesMessage(ValidationError, "already been submitted"):
            services.submit(self.w.alice, report, report_data(self.w.program), declaration=True)


class TransitionTests(Base):
    def setUp(self):
        super().setUp()
        self.report = submitted_report(self.w.alice, self.w.program)
        self.original = submitted_report(self.w.bob, self.w.program, title="Original")

    def attempt(self, report, status):
        kwargs = {"reason": "Because."}
        if status == S.DUPLICATE:
            kwargs["duplicate_of"] = self.original
        if status == S.ACCEPTED and not report.final_severity:
            report = services.set_severity(self.w.owner, report, severity="low", reason="Low.")
        return services.change_status(
            self.w.owner, report, new_status=status, expected_status=report.status, **kwargs
        )

    def test_full_matrix(self):
        """Every (from, to) pair: allowed ones succeed, all others are refused."""
        paths = {
            S.SUBMITTED: [],
            S.TRIAGING: ["triaging"],
            S.NEEDS_INFO: ["needs_info"],
            S.ACCEPTED: ["accepted"],
            S.RESOLVED: ["accepted", "resolved"],
            S.CLOSED: ["accepted", "resolved", "closed"],
            **{outcome: [outcome] for outcome in OUTCOME_STATUSES},
        }
        for start, path in paths.items():
            for target in S.values:
                with self.subTest(start=start, target=target):
                    report = submitted_report(self.w.alice, self.w.program)
                    for step in path:
                        report = self.attempt(report, step)
                    if target in services.allowed_transitions(start):
                        self.assertEqual(self.attempt(report, target).status, target)
                    else:
                        with self.assertRaises(ValidationError):
                            self.attempt(report, target)

    def test_reasons_required(self):
        for status in OUTCOME_STATUSES:
            with self.subTest(status=status), self.assertRaises(ValidationError) as caught:
                services.change_status(
                    self.w.owner,
                    self.report,
                    new_status=status,
                    expected_status="submitted",
                    duplicate_of=self.original,
                )
            self.assertIn("reason", caught.exception.message_dict)
        rejected = move(self.w.owner, self.report, "rejected", reason="Not valid.")
        with self.assertRaises(ValidationError):  # reopening needs a reason too
            services.change_status(self.w.owner, rejected, new_status="triaging", expected_status="rejected")
        reopened = services.change_status(
            self.w.owner, rejected, new_status="triaging", expected_status="rejected", reason="New evidence."
        )
        self.assertEqual(reopened.status, "triaging")

    def test_accept_needs_final_severity(self):
        with self.assertRaisesMessage(ValidationError, "Set the final severity"):
            services.change_status(
                self.w.owner, self.report, new_status="accepted", expected_status="submitted"
            )

    def test_duplicate_needs_valid_original(self):
        foreign = submitted_report(self.w.bob, self.w.other_program)
        draft = services.create_draft(self.w.bob, self.w.program, {})
        for original in (None, self.report, foreign, draft):
            with self.subTest(original=original), self.assertRaises(ValidationError):
                services.change_status(
                    self.w.owner,
                    self.report,
                    new_status="duplicate",
                    expected_status="submitted",
                    reason="Dup.",
                    duplicate_of=original,
                )
        dup = services.change_status(
            self.w.owner,
            self.report,
            new_status="duplicate",
            expected_status="submitted",
            reason="Same issue.",
            duplicate_of=self.original,
        )
        self.assertEqual(dup.duplicate_of, self.original)
        closed = move(self.w.owner, dup, "closed")
        self.assertEqual(closed.duplicate_of, self.original)  # kept after closing
        reopened_dup = submitted_report(self.w.alice, self.w.program)
        reopened_dup = move(
            self.w.owner, reopened_dup, "duplicate", reason="Dup.", duplicate_of=self.original
        )
        reopened = move(self.w.owner, reopened_dup, "triaging", reason="Different after all.")
        self.assertIsNone(reopened.duplicate_of)

    def test_stale_and_permissions(self):
        with self.assertRaisesMessage(ValidationError, "changed since you opened"):
            services.change_status(
                self.w.owner, self.report, new_status="triaging", expected_status="triaging"
            )
        for user in (self.w.alice, self.w.other_owner, self.admin):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.change_status(user, self.report, new_status="triaging", expected_status="submitted")

    def test_timestamps_set_once(self):
        report = move(self.w.owner, self.report, "triaging")
        first = report.first_response_at
        self.assertIsNotNone(first)
        self.assertIsNone(report.triaged_at)
        report = move(self.w.owner, report, "accepted", "resolved", "closed")
        self.assertEqual(report.first_response_at, first)
        self.assertIsNotNone(report.triaged_at)
        self.assertIsNotNone(report.resolved_at)
        self.assertIsNotNone(report.closed_at)

    def test_audit_and_history(self):
        report = move(self.w.owner, self.report, "triaging", "needs_info")
        self.assertEqual(
            list(report.status_changes.values_list("to_status", flat=True)),
            ["submitted", "triaging", "needs_info"],
        )
        summaries = (
            AuditLog.objects.filter(action="report.status_changed")
            .order_by("id")
            .values_list("summary", flat=True)
        )
        self.assertEqual(
            list(summaries),
            [
                "Report status changed from Submitted to Triaging",
                "Report status changed from Triaging to Needs information",
            ],
        )


class SeverityTests(Base):
    def setUp(self):
        super().setUp()
        self.report = submitted_report(self.w.alice, self.w.program)

    def test_set_and_change(self):
        report = services.set_severity(self.w.owner, self.report, severity="medium", reason="Limited impact.")
        report = services.set_severity(
            self.w.owner, report, severity="critical", reason="Chains to takeover."
        )
        self.assertEqual((report.final_severity, report.suggested_severity), ("critical", "high"))
        history = list(report.severity_changes.values_list("from_severity", "to_severity"))
        self.assertEqual(history, [(None, "medium"), ("medium", "critical")])
        self.assertEqual(AuditLog.objects.filter(action="report.severity_changed").count(), 2)
        self.assertIsNone(report.first_response_at)  # severity changes are not a response

    def test_refusals(self):
        for kwargs in ({"severity": "extreme", "reason": "x"}, {"severity": "low", "reason": " "}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                services.set_severity(self.w.owner, self.report, **kwargs)
        services.set_severity(self.w.owner, self.report, severity="low", reason="x")
        with self.assertRaisesMessage(ValidationError, "already has this severity"):
            services.set_severity(self.w.owner, self.report, severity="low", reason="again")
        with self.assertRaises(PermissionDenied):
            services.set_severity(self.w.alice, self.report, severity="high", reason="Mine is critical")
        closed = move(self.w.owner, self.report, "accepted", "resolved", "closed")
        with self.assertRaises(ValidationError):
            services.set_severity(self.w.owner, closed, severity="high", reason="late")


class MessageTests(Base):
    def setUp(self):
        super().setUp()
        self.report = submitted_report(self.w.alice, self.w.program)

    def test_internal_note_does_not_count_as_response(self):
        services.add_message(self.w.owner, self.report, body="Looks real", visibility="internal")
        self.report.refresh_from_db()
        self.assertIsNone(self.report.first_response_at)
        message = services.add_message(self.w.owner, self.report, body="Thanks, looking into it.")
        self.report.refresh_from_db()
        self.assertEqual(self.report.first_response_at, message.created_at)

    def test_researcher_reply_returns_needs_info_to_triaging(self):
        report = move(self.w.owner, self.report, "needs_info")
        first_response = report.first_response_at
        services.add_message(self.w.alice, report, body="Here is more detail.")
        report.refresh_from_db()
        self.assertEqual(report.status, "triaging")
        self.assertEqual(report.first_response_at, first_response)
        last = StatusChange.objects.filter(report=report).last()
        self.assertEqual((last.actor, last.reason), (self.w.alice, services.RESEARCHER_REPLIED))

    def test_who_may_post_what(self):
        with self.assertRaises(PermissionDenied):
            services.add_message(self.w.alice, self.report, body="secret", visibility="internal")
        for user in (self.w.bob, self.w.other_owner, self.admin):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.add_message(user, self.report, body="Hello")
        for body in ("", "   ", "x" * 5001):
            with self.subTest(length=len(body)), self.assertRaises(ValidationError):
                services.add_message(self.w.alice, self.report, body=body)
        self.assertFalse(Message.objects.exists())

    def test_no_messages_on_drafts_or_closed_reports(self):
        draft = services.create_draft(self.w.alice, self.w.program, {})
        with self.assertRaises(ValidationError):
            services.add_message(self.w.alice, draft, body="Hi")
        closed = move(self.w.owner, self.report, "accepted", "resolved", "closed")
        for user in (self.w.alice, self.w.owner):
            with self.subTest(user=user), self.assertRaisesMessage(ValidationError, "read-only"):
                services.add_message(user, closed, body="Late")


class ScopedQuerysetTests(Base):
    def test_visibility(self):
        mine = submitted_report(self.w.alice, self.w.program)
        draft = services.create_draft(self.w.alice, self.w.program, {})
        theirs = submitted_report(self.w.bob, self.w.other_program)
        self.assertEqual(set(Report.objects.for_researcher(self.w.alice)), {mine, draft})
        self.assertEqual(set(Report.objects.for_organizations([self.w.org.pk])), {mine})  # no drafts
        self.assertEqual(set(Report.objects.for_organizations([self.w.other_org.pk])), {theirs})

    def test_deleting_unused_asset_still_works(self):
        spare = make_asset(self.w.owner, self.w.program, identifier="spare.example")
        self.assertFalse(program_services.asset_is_referenced(spare))
        self.assertTrue(ScopeAsset.objects.filter(pk=spare.pk).exists())


class EdgeCaseTests(Base):
    def test_refusal_reasons_for_visitors_and_inactive_users(self):
        from django.contrib.auth.models import AnonymousUser

        self.assertIn("Sign in", services.reporting_refusal(AnonymousUser(), self.w.program))
        self.w.alice.is_active = False
        self.w.alice.save()
        self.assertIn("not active", services.reporting_refusal(self.w.alice, self.w.program))

    def test_long_reason_refused(self):
        report = submitted_report(self.w.alice, self.w.program)
        with self.assertRaises(ValidationError) as caught:
            services.change_status(
                self.w.owner, report, new_status="rejected", expected_status="submitted", reason="x" * 2001
            )
        self.assertIn("reason", caught.exception.message_dict)

    def test_invalid_visibility_and_severity_refused(self):
        report = submitted_report(self.w.alice, self.w.program)
        with self.assertRaises(ValidationError):
            services.add_message(self.w.owner, report, body="Hi", visibility="everyone")
        with self.assertRaises(ValidationError):
            services.create_draft(self.w.alice, self.w.program, {"suggested_severity": "extreme"})

    def test_asset_missing_from_revision_refused(self):
        """Backstop: the asset must be in scope in the revision the report links to."""
        from unittest import mock

        data = report_data(self.w.program)
        draft = services.create_draft(self.w.alice, self.w.program, data)
        from types import SimpleNamespace

        from programs.models import ProgramRevisionQuerySet

        empty = SimpleNamespace(snapshot={"assets": []}, number=1)
        with mock.patch.object(ProgramRevisionQuerySet, "get", return_value=empty):
            with self.assertRaises(ValidationError) as caught:
                services.submit(self.w.alice, draft, data, declaration=True)
        self.assertIn("asset", caught.exception.message_dict)
