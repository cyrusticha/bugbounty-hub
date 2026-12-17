"""Fixes F1–F4 from the Stage 2b-1 review.

F1: an asset never moves to another program.
F2: a published program never returns to Draft; its publication date is fixed.
F3: a program that has been published can never be deleted.
F4: a refused draft deletion is a normal message, rolled back with no audit entry.
Each rule is checked through the application and through direct SQL.
"""

from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from programs import services
from programs.models import Program, ProgramProtectedError, ScopeAsset, ScopeAssetProtectedError

from .helpers import force_published, force_retired, make_asset, make_owner, make_program

MOVED = "Scope assets cannot be moved to another program."
PERMANENT = "Published programs cannot return to Draft or change their publication date."
NO_DELETE = "Programs that have been published cannot be deleted."


def row(table, pk):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {table} WHERE id = %s", [pk])  # noqa: S608  (fixed table names)
        return cursor.fetchone()


class Base(TestCase):
    def setUp(self):
        self.owner, self.org = make_owner()
        self.program = make_program(self.owner)
        self.asset = make_asset(self.owner, self.program)
        self.other = make_program(self.owner, title="Other draft")

    def assert_sql_refused(self, message, sql, params):
        with self.assertRaisesMessage(IntegrityError, message), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, params)


class AssetTransferTests(Base):
    """F1, for draft and published programs alike."""

    def check_all_paths_refused(self):
        before = row("programs_scopeasset", self.asset.pk)
        asset = ScopeAsset.objects.get(pk=self.asset.pk)
        asset.program = self.other
        with self.assertRaisesMessage(ScopeAssetProtectedError, MOVED):
            asset.save()
        with self.assertRaisesMessage(ScopeAssetProtectedError, MOVED):
            ScopeAsset.objects.filter(pk=self.asset.pk).update(program=self.other)
        with self.assertRaisesMessage(ScopeAssetProtectedError, MOVED):
            ScopeAsset.objects.filter(pk=self.asset.pk).update(program_id=self.other.pk)
        with self.assertRaisesMessage(ScopeAssetProtectedError, MOVED), transaction.atomic():
            ScopeAsset.objects.bulk_update([asset], ["program"])
        self.assert_sql_refused(
            MOVED,
            "UPDATE programs_scopeasset SET program_id = %s WHERE id = %s",
            [self.other.pk, self.asset.pk],
        )
        self.assertEqual(row("programs_scopeasset", self.asset.pk), before)

    def test_draft_asset_cannot_move(self):
        self.check_all_paths_refused()

    def test_published_asset_cannot_move_then_be_deleted(self):
        force_published(self.program)
        self.check_all_paths_refused()
        self.assert_sql_refused(
            "Assets of published programs cannot be deleted",
            "DELETE FROM programs_scopeasset WHERE id = %s",
            [self.asset.pk],
        )

    def test_retired_asset_cannot_move(self):
        force_retired(self.asset)
        before = row("programs_scopeasset", self.asset.pk)
        # Two triggers apply; SQLite reports whichever fires first. Either refuses.
        with self.assertRaises(IntegrityError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE programs_scopeasset SET program_id = %s WHERE id = %s",
                    [self.other.pk, self.asset.pk],
                )
        self.assertEqual(row("programs_scopeasset", self.asset.pk), before)

    def test_same_program_and_other_fields_still_allowed(self):
        ScopeAsset.objects.filter(pk=self.asset.pk).update(program=self.program, notes="same program")
        asset = ScopeAsset.objects.get(pk=self.asset.pk)
        asset.notes = "saved"
        asset.save()
        ScopeAsset.objects.bulk_update([asset], ["program", "notes"])
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE programs_scopeasset SET program_id = program_id, notes = 'sql' WHERE id = %s",
                [asset.pk],
            )
        asset.refresh_from_db()
        self.assertEqual((asset.program_id, asset.notes), (self.program.pk, "sql"))


class PublicationPermanenceTests(Base):
    """F2."""

    def setUp(self):
        super().setUp()
        force_published(self.program)
        self.published_at = self.program.published_at

    def test_model_save_refused(self):
        changes = [
            {"status": "draft", "published_at": None, "current_revision": 0},
            {"published_at": None},
            {"published_at": self.published_at + timedelta(days=1)},
            {"status": "draft"},
        ]
        for values in changes:
            program = Program.objects.get(pk=self.program.pk)
            for field, value in values.items():
                setattr(program, field, value)
            with self.subTest(values=values), self.assertRaisesMessage(ProgramProtectedError, PERMANENT):
                program.save()

    def test_bulk_operations_refused(self):
        published = Program.objects.filter(pk=self.program.pk)
        for values in (
            {"status": "draft", "published_at": None, "current_revision": 0},
            {"published_at": timezone.now()},
            {"published_at": None},
            {"status": "draft"},
        ):
            with self.subTest(values=values), self.assertRaisesMessage(ProgramProtectedError, PERMANENT):
                published.update(**values)
        program = Program.objects.get(pk=self.program.pk)
        program.published_at = timezone.now()
        with self.assertRaisesMessage(ProgramProtectedError, PERMANENT), transaction.atomic():
            Program.objects.bulk_update([program], ["published_at"])
        program = Program.objects.get(pk=self.program.pk)
        program.status = "draft"
        with self.assertRaisesMessage(ProgramProtectedError, PERMANENT), transaction.atomic():
            Program.objects.bulk_update([program], ["status"])

    def test_raw_sql_refused(self):
        before = row("programs_program", self.program.pk)
        attempts = [
            (
                "UPDATE programs_program SET status = 'draft', published_at = NULL, "
                "current_revision = 0 WHERE id = %s",
                [],
            ),
            ("UPDATE programs_program SET published_at = NULL WHERE id = %s", []),
            (
                "UPDATE programs_program SET published_at = %s WHERE id = %s",
                [timezone.now() + timedelta(days=1)],
            ),
            ("UPDATE programs_program SET status = 'draft' WHERE id = %s", []),
        ]
        for sql, params in attempts:
            with self.subTest(sql=sql):
                self.assert_sql_refused(PERMANENT, sql, [*params, self.program.pk])
        self.assertEqual(row("programs_program", self.program.pk), before)

    def test_unpublish_then_delete_asset_bypass_closed(self):
        """The two-step bypass found in review: both steps are refused."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE programs_program SET status = 'draft', published_at = NULL, current_revision = 0 "
                    "WHERE id = %s",
                    [self.program.pk],
                )
                cursor.execute("DELETE FROM programs_scopeasset WHERE id = %s", [self.asset.pk])
        self.assertTrue(ScopeAsset.objects.filter(pk=self.asset.pk).exists())

    def test_allowed_changes_still_work(self):
        # Moving between non-draft statuses and saving with the date unchanged (2b-2 needs these).
        Program.objects.filter(pk=self.program.pk).update(status="paused")
        program = Program.objects.get(pk=self.program.pk)
        program.status = "published"
        program.title = "Renamed"
        program.save()
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE programs_program SET status = 'closed', published_at = published_at WHERE id = %s",
                [self.program.pk],
            )
        program.refresh_from_db()
        self.assertEqual((program.status, program.published_at), ("closed", self.published_at))

    def test_publishing_a_draft_is_still_allowed(self):
        published = force_published(self.other)
        self.assertIsNotNone(published.published_at)
        draft = make_program(self.owner, title="Third")
        draft.status, draft.published_at, draft.current_revision = "published", timezone.now(), 1
        draft.exclusions, draft.testing_rules = "x", "y"
        draft.save()
        self.assertEqual(Program.objects.get(pk=draft.pk).status, "published")


class PublishedProgramDeletionTests(Base):
    """F3: a program that has ever been published can never be deleted."""

    def test_model_and_queryset_delete_refused_even_without_assets(self):
        empty = force_published(make_program(self.owner, title="No assets"))
        with self.assertRaisesMessage(ProgramProtectedError, NO_DELETE):
            empty.delete()
        with self.assertRaisesMessage(ProgramProtectedError, NO_DELETE):
            Program.objects.filter(pk=empty.pk).delete()
        self.assertTrue(Program.objects.filter(pk=empty.pk).exists())

    def test_refused_in_every_status_after_publication(self):
        empty = force_published(make_program(self.owner, title="No assets"))
        for status in ("published", "paused", "closed"):
            Program.objects.filter(pk=empty.pk).update(status=status)
            with self.subTest(status=status):
                self.assert_sql_refused(NO_DELETE, "DELETE FROM programs_program WHERE id = %s", [empty.pk])

    def test_raw_sql_cannot_delete_program_or_cascade_to_assets(self):
        force_published(self.program)
        program_before = row("programs_program", self.program.pk)
        asset_before = row("programs_scopeasset", self.asset.pk)
        self.assert_sql_refused(NO_DELETE, "DELETE FROM programs_program WHERE id = %s", [self.program.pk])
        self.assertEqual(row("programs_program", self.program.pk), program_before)
        self.assertEqual(row("programs_scopeasset", self.asset.pk), asset_before)

    def test_no_cascade_rule_in_schema(self):
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA foreign_key_list(programs_scopeasset)")
            rules = {(row[2], row[6]) for row in cursor.fetchall()}  # (table, on_delete)
        self.assertIn(("programs_program", "NO ACTION"), rules)

    def test_service_refuses_published_program(self):
        force_published(self.program)
        with self.assertRaisesMessage(Exception, "Only draft programs"):
            services.delete_program(self.owner, self.program)

    def test_draft_program_can_still_be_deleted(self):
        services.delete_program(self.owner, self.other)
        self.assertFalse(Program.objects.filter(pk=self.other.pk).exists())

    def test_triggers_exist(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'programs_program'"
            )
            names = {row[0] for row in cursor.fetchall()}
        self.assertEqual(
            names, {"programs_program_publication_permanent", "programs_program_published_no_delete"}
        )


class DraftDeletionRefusalTests(Base):
    """F4: a draft holding a retired asset (only possible through direct SQL)."""

    def setUp(self):
        super().setUp()
        force_retired(self.asset)
        self.baseline = AuditLog.objects.order_by("-id").values_list("id", flat=True).first() or 0

    def assert_nothing_changed(self):
        self.assertTrue(Program.objects.filter(pk=self.program.pk).exists())
        self.assertTrue(ScopeAsset.objects.filter(pk=self.asset.pk).exists())
        self.assertFalse(AuditLog.objects.filter(id__gt=self.baseline).exists())

    def test_service_gives_validation_error_and_rolls_back(self):
        with self.assertRaisesMessage(Exception, services.RETIRED_IN_DRAFT) as caught:
            services.delete_program(self.owner, self.program)
        self.assertEqual(type(caught.exception).__name__, "ValidationError")
        self.assert_nothing_changed()

    def test_page_shows_message(self):
        self.client.force_login(self.owner)
        self.baseline = AuditLog.objects.order_by("-id").values_list("id", flat=True).first()
        response = self.client.post(reverse("programs:delete", args=[self.program.slug]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cannot be deleted")
        self.assert_nothing_changed()

    def test_database_refusal_after_audit_entry_rolls_it_back(self):
        """If the service's own check is skipped, the model and the trigger still
        refuse after the audit entry is written; the whole transaction is undone."""
        from unittest import mock

        from programs.models import ScopeAssetQuerySet

        with mock.patch.object(ScopeAssetQuerySet, "exists", return_value=False):
            with self.assertRaises(Exception) as caught:
                services.delete_program(self.owner, self.program)
        self.assertEqual(type(caught.exception).__name__, "ValidationError")
        self.assertIsInstance(caught.exception.__cause__, IntegrityError)  # the trigger refused it
        self.assert_nothing_changed()


class AllowedProgramBulkOperationTests(Base):
    """The guards refuse only what breaks publication permanence."""

    def test_draft_programs_bulk_delete_and_update(self):
        Program.objects.filter(pk=self.other.pk).update(status="draft", published_at=None)
        program = Program.objects.get(pk=self.program.pk)
        program.title = "Bulk renamed"
        Program.objects.bulk_update([program], ["title", "status", "published_at"])
        self.assertEqual(Program.objects.get(pk=self.program.pk).title, "Bulk renamed")
        ScopeAsset.objects.filter(program=self.other).delete()
        Program.objects.filter(pk=self.other.pk).delete()
        self.assertFalse(Program.objects.filter(pk=self.other.pk).exists())

    def test_published_program_bulk_update_keeping_date(self):
        force_published(self.program)
        program = Program.objects.get(pk=self.program.pk)
        program.status = "paused"
        Program.objects.bulk_update([program], ["status", "published_at"])
        self.assertEqual(Program.objects.get(pk=self.program.pk).status, "paused")


class ServiceConversionTests(Base):
    def test_protection_error_inside_a_service_becomes_validation_error(self):
        from unittest import mock

        from django.core.exceptions import ValidationError

        baseline = AuditLog.objects.order_by("-id").values_list("id", flat=True).first()
        with mock.patch.object(Program, "delete", side_effect=ProgramProtectedError(NO_DELETE)):
            with self.assertRaisesMessage(ValidationError, NO_DELETE):
                services.delete_program(self.owner, self.other)
        self.assertTrue(Program.objects.filter(pk=self.other.pk).exists())
        self.assertFalse(AuditLog.objects.filter(id__gt=baseline).exists())
