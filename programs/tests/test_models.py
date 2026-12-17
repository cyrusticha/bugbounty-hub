"""Database rules on programs, reward tiers and categories."""

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from programs.models import (
    DEFAULT_DISCLOSURE_POLICY,
    Program,
    RewardTier,
    ScopeAsset,
    VulnerabilityCategory,
)

from .helpers import force_retired, make_asset, make_owner, make_program


class CategoryTests(TestCase):
    def test_twenty_categories_loaded_in_order(self):
        categories = list(VulnerabilityCategory.objects.all())
        self.assertEqual(len(categories), 20)
        self.assertEqual(categories[0].name, "Broken access control / IDOR")
        self.assertEqual(categories[-1].name, "Other (explain in the summary)")
        self.assertTrue(all(c.is_active and c.description == "" for c in categories))
        self.assertEqual(VulnerabilityCategory.objects.get(name="SQL injection").cwe_ids, "CWE-89")

    def test_name_unique_regardless_of_case(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            VulnerabilityCategory.objects.create(name="sql INJECTION", group="Injection")

    def test_str(self):
        self.assertEqual(str(VulnerabilityCategory.objects.get(name="Open redirect")), "Open redirect")


class ProgramConstraintTests(TestCase):
    def setUp(self):
        self.owner, self.org = make_owner()
        self.program = make_program(self.owner)

    def assert_refused(self, **values):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Program.objects.filter(pk=self.program.pk).update(**values)

    def test_new_program_defaults(self):
        program = self.program
        self.assertEqual(program.status, "draft")
        self.assertEqual(program.current_revision, 0)
        self.assertIsNone(program.published_at)
        self.assertEqual(program.reward_currency, "USD")
        self.assertEqual(program.program_type, "public_bounty")
        self.assertEqual(program.disclosure_policy, DEFAULT_DISCLOSURE_POLICY)
        self.assertNotIn("keep you informed", DEFAULT_DISCLOSURE_POLICY)
        self.assertIn("written consent", DEFAULT_DISCLOSURE_POLICY)
        self.assertEqual(str(program), "Acme Web")

    def test_required_text_and_choices(self):
        for values in (
            {"title": ""},
            {"summary": ""},
            {"description": ""},
            {"slug": ""},
            {"status": "archived"},
            {"program_type": "private"},
            {"reward_currency": "GBP"},
        ):
            with self.subTest(values=values):
                self.assert_refused(**values)

    def test_draft_iff_unpublished_and_revision_matches(self):
        now = timezone.now()
        self.assert_refused(published_at=now)  # draft with a publish date
        self.assert_refused(status="paused", current_revision=1)  # not draft without a date
        self.assert_refused(status="paused", published_at=now, current_revision=0)
        self.assert_refused(current_revision=1)  # draft with a revision

    def test_published_needs_rules(self):
        base = {"status": "published", "published_at": timezone.now(), "current_revision": 1}
        self.assert_refused(**base)  # no exclusions or testing rules
        self.assert_refused(**base, exclusions="x", testing_rules="y", disclosure_policy="")
        Program.objects.filter(pk=self.program.pk).update(**base, exclusions="x", testing_rules="y")
        # Paused may be saved with an empty rule (decision D5: re-checked on resume).
        Program.objects.filter(pk=self.program.pk).update(status="paused", exclusions="")

    def test_slug_unique(self):
        other = make_program(self.owner, title="Other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Program.objects.filter(pk=other.pk).update(slug=self.program.slug)


class AssetConstraintTests(TestCase):
    def setUp(self):
        self.owner, _ = make_owner()
        self.program = make_program(self.owner)
        self.asset = make_asset(self.owner, self.program)

    def test_type_and_identifier_rules(self):
        for values in ({"asset_type": "printer"}, {"identifier": ""}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                ScopeAsset.objects.filter(pk=self.asset.pk).update(**values)

    def test_retired_iff_date(self):
        for values in ({"is_retired": True}, {"retired_at": timezone.now()}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                ScopeAsset.objects.filter(pk=self.asset.pk).update(**values)

    def test_identifier_unique_among_active_only(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ScopeAsset.objects.create(
                program=self.program, asset_type="url", identifier=self.asset.identifier
            )
        force_retired(self.asset)
        again = ScopeAsset.objects.create(
            program=self.program, asset_type="url", identifier=self.asset.identifier
        )
        self.assertFalse(again.is_retired)
        self.assertEqual(str(again), self.asset.identifier)


class RewardTierConstraintTests(TestCase):
    """D6: the database refuses non-integer, out-of-range and fractional-XAF amounts,
    including values written with raw SQL."""

    def setUp(self):
        self.owner, _ = make_owner()
        self.program = make_program(self.owner)
        self.tier = RewardTier.objects.create(
            program=self.program, severity="low", currency="USD", min_amount_minor=1050, max_amount_minor=5000
        )

    def raw_update(self, sql, params):
        with self.assertRaises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            # sql is a fixed string from this test file; values are parameters.
            cursor.execute(f"UPDATE programs_rewardtier SET {sql} WHERE id = %s", [*params, self.tier.pk])  # noqa: S608

    def test_valid_usd_cents_stored_exactly(self):
        self.tier.refresh_from_db()
        self.assertEqual((self.tier.min_amount_minor, self.tier.max_amount_minor), (1050, 5000))
        self.assertEqual(str(self.tier), "Low reward")

    def test_raw_sql_non_integer_refused(self):
        self.raw_update("min_amount_minor = %s", [12.5])
        self.raw_update("max_amount_minor = %s", ["12abc"])
        self.raw_update("max_amount_minor = %s", ["5000.5"])

    def test_raw_sql_range_refused(self):
        self.raw_update("min_amount_minor = %s", [-1])
        self.raw_update("max_amount_minor = %s", [999_999_999_999 + 1])
        self.raw_update("min_amount_minor = %s", [6000])  # more than the maximum

    def test_raw_sql_xaf_fraction_refused(self):
        self.raw_update("currency = %s", ["XAF"])  # 10.50 would become fractional XAF
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE programs_rewardtier SET currency = 'XAF', min_amount_minor = 1000, "
                "max_amount_minor = 5000 WHERE id = %s",
                [self.tier.pk],
            )
        self.raw_update("min_amount_minor = %s", [1001])

    def test_currency_and_severity_valid_and_unique(self):
        self.raw_update("currency = %s", ["GBP"])
        self.raw_update("severity = %s", ["extreme"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            RewardTier.objects.create(
                program=self.program, severity="low", currency="USD", min_amount_minor=0, max_amount_minor=1
            )
