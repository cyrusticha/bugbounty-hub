"""Database rules on reports and the append-only history (section 3.7)."""

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from reports.models import HistoryImmutableError, Message, Report, SeverityChange, StatusChange

from .helpers import World, move, report_data, submitted_report


def sql(statement, params):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


class ReportConstraintTests(TestCase):
    def setUp(self):
        self.w = World()
        self.report = submitted_report(self.w.alice, self.w.program)

    def test_draft_has_no_reference(self):
        draft = Report.objects.create(program=self.w.program, researcher=self.w.alice, reference="")
        self.assertIsNone(Report.objects.get(pk=draft.pk).reference)  # empty string becomes NULL
        with self.assertRaises(IntegrityError):
            sql("UPDATE reports_report SET reference = 'BB-X' WHERE id = %s", [draft.pk])
        with self.assertRaises(IntegrityError):
            sql("UPDATE reports_report SET submitted_at = %s WHERE id = %s", [timezone.now(), draft.pk])

    def test_non_draft_must_be_complete(self):
        draft = Report.objects.create(program=self.w.program, researcher=self.w.alice)
        with self.assertRaises(IntegrityError):
            sql(
                "UPDATE reports_report SET status = 'submitted', reference = 'BB-1' WHERE id = %s", [draft.pk]
            )

    def test_reference_unique(self):
        second = submitted_report(self.w.bob, self.w.program)
        self.assertNotEqual(second.reference, self.report.reference)
        draft = Report.objects.create(program=self.w.program, researcher=self.w.bob)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Report.objects.filter(pk=draft.pk).update(
                **{f: getattr(second, f) for f in ("reference",)}, status="submitted"
            )

    def test_duplicate_rules(self):
        with self.assertRaises(IntegrityError):  # duplicate without original
            sql("UPDATE reports_report SET status = 'duplicate' WHERE id = %s", [self.report.pk])
        other = submitted_report(self.w.bob, self.w.program)
        with self.assertRaises(IntegrityError):  # an original on a non-duplicate status
            sql("UPDATE reports_report SET duplicate_of_id = %s WHERE id = %s", [other.pk, self.report.pk])

    def test_choice_values_checked(self):
        for column, value in (("status", "lost"), ("final_severity", "extreme")):
            with self.subTest(column=column), self.assertRaises(IntegrityError):
                sql(f"UPDATE reports_report SET {column} = %s WHERE id = %s", [value, self.report.pk])  # noqa: S608

    def test_str_and_display_title(self):
        draft = Report.objects.create(program=self.w.program, researcher=self.w.alice)
        self.assertEqual(str(draft), "Untitled draft")
        self.assertEqual(str(self.report), self.report.reference)


class SubmittedReportTriggerTests(TestCase):
    """FR-REPORT-09/12: submitted content can't be changed, even with SQL."""

    def setUp(self):
        self.w = World()
        self.report = submitted_report(self.w.alice, self.w.program)

    def test_content_and_snapshot_frozen(self):
        for column, value in (
            ("title", "Changed"),
            ("proof_of_concept", "edited"),
            ("asset_identifier_snapshot", "evil.example"),
            ("reference", "BB-0000-00001"),
            ("submitted_at", timezone.now()),
            ("researcher_id", self.w.bob.pk),
            ("status", "draft"),
        ):
            with self.subTest(column=column), self.assertRaisesMessage(IntegrityError, "cannot be edited"):
                sql(f"UPDATE reports_report SET {column} = %s WHERE id = %s", [value, self.report.pk])  # noqa: S608
        self.report.refresh_from_db()
        self.assertEqual(self.report.title, "IDOR on invoices")

    def test_set_once_timestamps(self):
        report = move(self.w.owner, self.report, "triaging")
        self.assertIsNotNone(report.first_response_at)
        with self.assertRaisesMessage(IntegrityError, "cannot be edited"):
            sql("UPDATE reports_report SET first_response_at = NULL WHERE id = %s", [report.pk])

    def test_workflow_columns_still_change(self):
        sql("UPDATE reports_report SET status = 'triaging' WHERE id = %s", [self.report.pk])
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "triaging")

    def test_only_drafts_can_be_deleted(self):
        with self.assertRaisesMessage(IntegrityError, "Only drafts can be deleted"):
            sql("DELETE FROM reports_report WHERE id = %s", [self.report.pk])
        draft = Report.objects.create(program=self.w.program, researcher=self.w.alice)
        sql("DELETE FROM reports_report WHERE id = %s", [draft.pk])

    def test_drafts_stay_editable(self):
        draft = Report.objects.create(program=self.w.program, researcher=self.w.alice, **{"title": "x"})
        sql("UPDATE reports_report SET title = 'y' WHERE id = %s", [draft.pk])


class AppendOnlyHistoryTests(TestCase):
    def setUp(self):
        self.w = World()
        report = submitted_report(self.w.alice, self.w.program)
        from reports import services

        services.set_severity(self.w.owner, report, severity="low", reason="Minor.")
        services.add_message(self.w.owner, report, body="Thanks", visibility="internal")
        self.rows = [StatusChange.objects.first(), SeverityChange.objects.first(), Message.objects.first()]

    def test_application_refuses_changes(self):
        for row in self.rows:
            model = type(row)
            for call in (
                row.save,
                row.delete,
                lambda m=model: m.objects.update(created_at=timezone.now()),
                lambda m=model: m.objects.all().delete(),
                lambda m=model, r=row: m.objects.bulk_update([r], ["created_at"]),
            ):
                with self.subTest(model=model.__name__), self.assertRaises(HistoryImmutableError):
                    call()

    def test_sql_refuses_changes(self):
        for row in self.rows:
            table = type(row)._meta.db_table
            for statement in (
                f"UPDATE {table} SET created_at = created_at WHERE id = %s",  # noqa: S608 (model table name)
                f"DELETE FROM {table} WHERE id = %s",  # noqa: S608 (model table name)
            ):
                with (
                    self.subTest(statement=statement),
                    self.assertRaisesMessage(IntegrityError, "Report history"),
                ):
                    sql(statement, [row.pk])

    def test_history_row_rules(self):
        report = Report.objects.submitted().first()
        with self.assertRaises(IntegrityError), transaction.atomic():
            StatusChange.objects.create(
                report=report, from_status="triaging", to_status="triaging", actor=self.w.owner
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Message.objects.create(report=report, author=self.w.owner, body="")
        with self.assertRaises(IntegrityError), transaction.atomic():
            SeverityChange.objects.create(report=report, to_severity="low", actor=self.w.owner, reason="")

    def test_triggers_exist(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'reports_%'")
            names = {row[0] for row in cursor.fetchall()}
        self.assertEqual(len(names), 12)  # 8 for reports and history, 4 for rewards and disputes

    def test_draft_data_helper(self):
        self.assertEqual(report_data(self.w.program)["suggested_severity"], "high")
