"""Decisions D14 and D15: retired assets are frozen and assets of published
programs cannot be deleted, in the application and in the database itself."""

from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from programs.models import ScopeAsset, ScopeAssetProtectedError

from .helpers import force_published, force_retired, make_asset, make_owner, make_program

RETIRED = "Retired scope assets cannot be changed or deleted."
PUBLISHED = "Assets of published programs cannot be deleted"


def stored(asset):
    """The asset's columns exactly as the database holds them."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM programs_scopeasset WHERE id = %s", [asset.pk])
        return cursor.fetchone()


class RetiredAssetRawSqlTests(TestCase):
    """Direct SQL against an already-retired asset is refused by the triggers."""

    def setUp(self):
        owner, _ = make_owner()
        self.program = make_program(owner)
        self.asset = force_retired(make_asset(owner, self.program, notes="Main site"))
        self.before = stored(self.asset)

    def assert_sql_refused(self, sql, params=(), message=RETIRED):
        with self.assertRaisesMessage(IntegrityError, message), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, [*params, self.asset.pk])
        self.assertEqual(stored(self.asset), self.before)

    def test_every_update_refused(self):
        attempts = {
            "identifier": ("UPDATE programs_scopeasset SET identifier = %s WHERE id = %s", ["evil.example"]),
            "type": ("UPDATE programs_scopeasset SET asset_type = %s WHERE id = %s", ["url"]),
            "notes": ("UPDATE programs_scopeasset SET notes = %s WHERE id = %s", ["changed"]),
            "in scope": ("UPDATE programs_scopeasset SET in_scope = %s WHERE id = %s", [False]),
            "retirement date": (
                "UPDATE programs_scopeasset SET retired_at = %s WHERE id = %s",
                [timezone.now() - timedelta(days=30)],
            ),
            "reactivate": (
                "UPDATE programs_scopeasset SET is_retired = 0, retired_at = NULL WHERE id = %s",
                [],
            ),
            "no-op": ("UPDATE programs_scopeasset SET notes = notes WHERE id = %s", []),
        }
        for name, (sql, params) in attempts.items():
            with self.subTest(attempt=name):
                self.assert_sql_refused(sql, params)

    def test_delete_refused(self):
        self.assert_sql_refused("DELETE FROM programs_scopeasset WHERE id = %s")


class ActiveAssetControlTests(TestCase):
    """The triggers leave normal rows alone."""

    def setUp(self):
        owner, _ = make_owner()
        self.program = make_program(owner)
        self.asset = make_asset(owner, self.program)

    def test_active_asset_of_draft_can_be_updated_and_deleted_by_sql(self):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE programs_scopeasset SET notes = 'x' WHERE id = %s", [self.asset.pk])
            cursor.execute("DELETE FROM programs_scopeasset WHERE id = %s", [self.asset.pk])
        self.assertFalse(ScopeAsset.objects.filter(pk=self.asset.pk).exists())

    def test_retiring_an_active_asset_works_once(self):
        force_retired(self.asset)
        self.assertTrue(self.asset.is_retired)
        with self.assertRaises(IntegrityError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE programs_scopeasset SET is_retired = 1, retired_at = %s WHERE id = %s",
                    [timezone.now(), self.asset.pk],
                )

    def test_triggers_exist(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'programs_scopeasset'"
            )
            names = {row[0] for row in cursor.fetchall()}
        self.assertEqual(
            names,
            {
                "programs_scopeasset_retired_no_update",
                "programs_scopeasset_retired_no_delete",
                "programs_scopeasset_published_no_delete",
                "programs_scopeasset_program_fixed",
            },
        )


class PublishedProgramAssetTests(TestCase):
    """D15: once a program has been published its assets can't be deleted."""

    def setUp(self):
        owner, _ = make_owner()
        self.program = make_program(owner)
        self.asset = make_asset(owner, self.program)
        force_published(self.program)

    def test_raw_sql_delete_refused(self):
        with self.assertRaisesMessage(IntegrityError, PUBLISHED), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM programs_scopeasset WHERE id = %s", [self.asset.pk])
        self.assertTrue(ScopeAsset.objects.filter(pk=self.asset.pk).exists())

    def test_refused_while_paused_and_closed_too(self):
        for status in ("paused", "closed"):
            self.program.__class__.objects.filter(pk=self.program.pk).update(status=status)
            with self.subTest(status=status), self.assertRaises(IntegrityError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("DELETE FROM programs_scopeasset WHERE id = %s", [self.asset.pk])

    def test_model_and_queryset_delete_refused(self):
        with self.assertRaisesMessage(ScopeAssetProtectedError, PUBLISHED):
            self.asset.delete()
        with self.assertRaisesMessage(ScopeAssetProtectedError, PUBLISHED):
            ScopeAsset.objects.filter(pk=self.asset.pk).delete()

    def test_active_asset_of_published_program_can_still_be_updated(self):
        # Editing published assets (with revisions) arrives in 2b-2; the database allows it.
        ScopeAsset.objects.filter(pk=self.asset.pk).update(notes="Staging only")
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.notes, "Staging only")


class RetiredAssetApplicationTests(TestCase):
    """The model, bulk operations and services refuse the same changes."""

    def setUp(self):
        owner, _ = make_owner()
        self.program = make_program(owner)
        self.asset = force_retired(make_asset(owner, self.program))
        self.other = make_asset(owner, self.program, identifier="api.acme.example")

    def test_save_refused_based_on_stored_state(self):
        self.asset.notes = "changed"
        with self.assertRaisesMessage(ScopeAssetProtectedError, RETIRED):
            self.asset.save()
        stale = ScopeAsset.objects.get(pk=self.asset.pk)
        stale.is_retired, stale.retired_at = False, None  # pretending in memory is not enough
        with self.assertRaisesMessage(ScopeAssetProtectedError, RETIRED):
            stale.save()

    def test_delete_refused(self):
        with self.assertRaisesMessage(ScopeAssetProtectedError, RETIRED):
            self.asset.delete()

    def test_bulk_operations_refused(self):
        everything = ScopeAsset.objects.filter(program=self.program)
        with self.assertRaisesMessage(ScopeAssetProtectedError, RETIRED):
            everything.update(notes="x")
        with self.assertRaisesMessage(ScopeAssetProtectedError, RETIRED):
            everything.delete()
        self.asset.notes = "x"
        with self.assertRaisesMessage(ScopeAssetProtectedError, RETIRED):
            ScopeAsset.objects.bulk_update([self.asset, self.other], ["notes"])
        self.assertEqual(ScopeAsset.objects.filter(program=self.program).count(), 2)

    def test_bulk_update_of_active_assets_allowed(self):
        self.other.notes = "bulk"
        ScopeAsset.objects.bulk_update([self.other], ["notes"])
        self.other.refresh_from_db()
        self.assertEqual(self.other.notes, "bulk")
