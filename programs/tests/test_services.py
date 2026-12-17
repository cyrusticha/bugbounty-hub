"""Service rules: ownership, Draft-only editing in 2b-1, slugs, assets and rewards."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.test import TestCase

from accounts.tests.helpers import PASSWORD, make_user
from audit.models import AuditLog
from programs import services
from programs.models import Program, RewardTier, ScopeAsset

from .helpers import force_closed, force_retired, make_asset, make_owner, make_program


class Base(TestCase):
    def setUp(self):
        self.owner, self.org = make_owner()
        self.other_owner, self.other_org = make_owner(email="other@example.com", org_name="Other Org")
        self.researcher = make_user(email="res@example.com", display_name="Researcher")
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.program = make_program(self.owner)
        self.audit_baseline = AuditLog.objects.order_by("-id").values_list("id", flat=True).first() or 0

    def new_audit(self):
        return list(AuditLog.objects.filter(id__gt=self.audit_baseline).values_list("action", flat=True))


class CreateProgramTests(Base):
    def test_creates_draft_for_own_organization_and_audits(self):
        program = services.create_program(self.owner, title="  Mobile  ", summary=" s ", description=" d ")
        self.assertEqual((program.title, program.summary, program.description), ("Mobile", "s", "d"))
        self.assertEqual(program.organization, self.org)
        self.assertEqual(program.created_by, self.owner)
        self.assertEqual(program.slug, "mobile")
        self.assertEqual(self.new_audit(), ["program.created"])
        entry = AuditLog.objects.latest("id")
        self.assertEqual((entry.summary, entry.target_id), ("Program created", str(program.pk)))

    def test_refused_for_admin_researcher_inactive_and_visitor(self):
        inactive = make_user(email="gone@example.com", display_name="Gone")
        inactive.is_active = False
        inactive.save()
        anonymous = mock.Mock(is_authenticated=False)
        for user in (self.admin, self.researcher, inactive, anonymous):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.create_program(user, title="X", summary="s", description="d")
        self.assertEqual(Program.objects.count(), 1)

    def test_blank_fields_refused(self):
        with self.assertRaises(ValidationError):
            services.create_program(self.owner, title="   ", summary="s", description="d")

    def test_slug_made_unique(self):
        second = make_program(self.owner, title="Acme Web")
        third = make_program(self.other_owner, title="Acme web!")
        self.assertEqual([second.slug, third.slug], ["acme-web-2", "acme-web-3"])
        self.assertEqual(make_program(self.owner, title="!!!").slug, "program")

    def test_database_refusal_becomes_validation_error(self):
        with (
            mock.patch.object(Program, "save", side_effect=IntegrityError),
            self.assertRaisesMessage(ValidationError, services.SAVE_FAILED),
        ):
            make_program(self.owner, title="Boom")


class DetailsAndRulesTests(Base):
    def test_title_change_regenerates_slug_while_draft(self):
        program, changed = services.update_details(
            self.owner, self.program, title="Acme Portal", summary="new", description=self.program.description
        )
        self.assertTrue(changed)
        self.assertEqual((program.slug, program.summary), ("acme-portal", "new"))

    def test_summary_change_keeps_slug_and_no_change_reported(self):
        program, changed = services.update_details(
            self.owner, self.program, title="Acme Web", summary="Other", description=self.program.description
        )
        self.assertEqual(program.slug, "acme-web")
        _, changed = services.update_details(
            self.owner, program, title="Acme Web", summary="Other", description=self.program.description
        )
        self.assertFalse(changed)

    def test_edits_are_not_audited(self):
        services.update_details(self.owner, self.program, title="T2", summary="s", description="d")
        services.update_rules(self.owner, self.program, exclusions="DoS")
        self.assertEqual(self.new_audit(), [])

    def test_rules_update(self):
        program, changed = services.update_rules(
            self.owner, self.program, exclusions=" DoS ", testing_rules="No scanners", eligibility=""
        )
        self.assertTrue(changed)
        self.assertEqual((program.exclusions, program.testing_rules), ("DoS", "No scanners"))
        _, changed = services.update_rules(self.owner, program, exclusions="DoS")
        self.assertFalse(changed)
        with self.assertRaises(TypeError):
            services.update_rules(self.owner, program, status="published")

    def test_other_organization_and_admin_refused(self):
        for user in (self.other_owner, self.researcher):
            with self.subTest(user=user), self.assertRaises(PermissionDenied):
                services.update_details(user, self.program, title="Hijack", summary="s", description="d")
        with self.assertRaises(PermissionDenied):
            services.update_rules(self.admin, self.program, exclusions="x")
        self.program.refresh_from_db()
        self.assertEqual(self.program.title, "Acme Web")

    def test_closed_programs_are_read_only(self):
        force_closed(self.program)
        calls = (
            lambda: services.update_details(
                self.owner, self.program, title="X", summary="s", description="d"
            ),
            lambda: services.update_rules(self.owner, self.program, exclusions="x"),
            lambda: services.update_rewards(
                self.owner, self.program, currency="USD", reward_terms="", tiers={}
            ),
            lambda: make_asset(self.owner, self.program, identifier="new.example"),
            lambda: services.delete_program(self.owner, self.program),
        )
        for call in calls:
            with (
                self.subTest(call=call),
                self.assertRaisesMessage(ValidationError, services.CLOSED_READ_ONLY),
            ):
                call()

    def test_stale_object_cannot_bypass_status(self):
        stale = Program.objects.get(pk=self.program.pk)
        force_closed(self.program)
        with self.assertRaisesMessage(ValidationError, services.CLOSED_READ_ONLY):
            services.update_details(self.owner, stale, title="X", summary="s", description="d")


class AssetServiceTests(Base):
    def test_add_edit_delete(self):
        asset = make_asset(self.owner, self.program, identifier=" app.acme.example ", notes=" main ")
        self.assertEqual((asset.identifier, asset.notes), ("app.acme.example", "main"))
        asset, changed = services.update_asset(
            self.owner, asset, asset_type="wildcard", identifier="*.acme.example", in_scope=False, notes=""
        )
        self.assertTrue(changed)
        self.assertEqual((asset.asset_type, asset.in_scope), ("wildcard", False))
        _, changed = services.update_asset(
            self.owner, asset, asset_type="wildcard", identifier="*.acme.example", in_scope=False, notes=""
        )
        self.assertFalse(changed)
        services.delete_asset(self.owner, asset)
        self.assertFalse(ScopeAsset.objects.exists())

    def test_duplicate_active_identifier_refused(self):
        make_asset(self.owner, self.program)
        with self.assertRaisesMessage(ValidationError, services.DUPLICATE_IDENTIFIER):
            make_asset(self.owner, self.program)
        other = make_asset(self.owner, self.program, identifier="api.acme.example")
        with self.assertRaisesMessage(ValidationError, services.DUPLICATE_IDENTIFIER):
            services.update_asset(
                self.owner, other, asset_type="domain", identifier="app.acme.example", in_scope=True
            )

    def test_retired_identifier_can_be_added_again(self):
        force_retired(make_asset(self.owner, self.program))
        again = make_asset(self.owner, self.program)
        self.assertFalse(again.is_retired)

    def test_invalid_type_refused(self):
        with self.assertRaises(ValidationError):
            make_asset(self.owner, self.program, asset_type="printer")

    def test_retired_asset_cannot_be_edited_or_deleted(self):
        asset = force_retired(make_asset(self.owner, self.program))
        with self.assertRaisesMessage(ValidationError, "Retired assets cannot be changed"):
            services.update_asset(self.owner, asset, asset_type="url", identifier="x", in_scope=True)
        with self.assertRaisesMessage(ValidationError, "Retired assets cannot be changed"):
            services.delete_asset(self.owner, asset)

    def test_no_reactivate_function_exists(self):
        self.assertFalse([name for name in dir(services) if "reactivat" in name or "unretire" in name])

    def test_other_organization_refused(self):
        asset = make_asset(self.owner, self.program)
        with self.assertRaises(PermissionDenied):
            services.update_asset(self.other_owner, asset, asset_type="url", identifier="x", in_scope=True)
        with self.assertRaises(PermissionDenied):
            services.delete_asset(self.other_owner, asset)
        with self.assertRaises(PermissionDenied):
            make_asset(self.other_owner, self.program, identifier="evil.example")

    def test_referenced_asset_locks_type_identifier_and_delete(self):
        """FR-PROG-14 (D4): switched on in Stage 4 when reports exist."""
        asset = make_asset(self.owner, self.program)
        self.assertFalse(services.asset_is_referenced(asset))
        with mock.patch.object(services, "asset_is_referenced", return_value=True):
            with self.assertRaisesMessage(ValidationError, "type and identifier cannot change"):
                services.update_asset(
                    self.owner, asset, asset_type="url", identifier=asset.identifier, in_scope=True
                )
            # Scope flag and notes stay editable.
            _, changed = services.update_asset(
                self.owner, asset, asset_type="domain", identifier=asset.identifier, in_scope=False, notes="n"
            )
            self.assertTrue(changed)
            with self.assertRaisesMessage(ValidationError, "used by a report"):
                services.delete_asset(self.owner, asset)
            with self.assertRaisesMessage(ValidationError, "used by reports"):
                services.delete_program(self.owner, self.program)


class RewardServiceTests(Base):
    def tiers(self):
        return {
            t.severity: (t.min_amount_minor, t.max_amount_minor, t.currency)
            for t in RewardTier.objects.filter(program=self.program)
        }

    def test_tiers_are_optional(self):
        program, changed = services.update_rewards(
            self.owner, self.program, currency="EUR", reward_terms=" Paid on fix ", tiers={}
        )
        self.assertTrue(changed)
        self.assertEqual((program.reward_currency, program.reward_terms), ("EUR", "Paid on fix"))
        self.assertEqual(self.tiers(), {})

    def test_set_replace_and_remove_tiers(self):
        services.update_rewards(
            self.owner,
            self.program,
            currency="USD",
            reward_terms="",
            tiers={"low": (1050, 5000), "high": (0, 100)},
        )
        self.assertEqual(self.tiers(), {"low": (1050, 5000, "USD"), "high": (0, 100, "USD")})
        _, changed = services.update_rewards(
            self.owner,
            self.program,
            currency="USD",
            reward_terms="",
            tiers={"low": (1050, 5000), "high": (0, 100)},
        )
        self.assertFalse(changed)
        services.update_rewards(
            self.owner, self.program, currency="XAF", reward_terms="", tiers={"low": (100, 500000)}
        )
        self.assertEqual(self.tiers(), {"low": (100, 500000, "XAF")})

    def test_tier_currency_always_matches_program(self):
        services.update_rewards(
            self.owner, self.program, currency="USD", reward_terms="", tiers={"low": (100, 200)}
        )
        services.update_rewards(
            self.owner, self.program, currency="EUR", reward_terms="", tiers={"low": (100, 200)}
        )
        self.program.refresh_from_db()
        self.assertEqual({t[2] for t in self.tiers().values()}, {self.program.reward_currency})

    def test_switch_to_xaf_refused_while_a_tier_has_cents(self):
        services.update_rewards(
            self.owner, self.program, currency="USD", reward_terms="", tiers={"low": (1050, 2000)}
        )
        with self.assertRaisesMessage(ValidationError, "XAF amounts must be whole"):
            services.update_rewards(
                self.owner, self.program, currency="XAF", reward_terms="", tiers={"low": (1050, 2000)}
            )
        self.program.refresh_from_db()
        self.assertEqual(self.program.reward_currency, "USD")
        self.assertEqual(self.tiers(), {"low": (1050, 2000, "USD")})

    def test_invalid_values_refused(self):
        bad_calls = [
            {"currency": "GBP", "tiers": {}},
            {"currency": "USD", "tiers": {"extreme": (1, 2)}},
            {"currency": "USD", "tiers": {"low": (5, 1)}},
            {"currency": "USD", "tiers": {"low": (-1, 1)}},
            {"currency": "USD", "tiers": {"low": (0, 999_999_999_999 + 1)}},
        ]
        for call in bad_calls:
            with self.subTest(call=call), self.assertRaises(ValidationError):
                services.update_rewards(self.owner, self.program, reward_terms="", **call)
        with self.assertRaises(TypeError):
            services.update_rewards(
                self.owner, self.program, currency="USD", reward_terms="", tiers={"low": (1.5, 2)}
            )
        self.assertEqual(self.tiers(), {})

    def test_other_organization_refused(self):
        with self.assertRaises(PermissionDenied):
            services.update_rewards(self.other_owner, self.program, currency="USD", reward_terms="", tiers={})


class DeleteProgramTests(Base):
    def test_deletes_draft_with_assets_and_tiers_and_audits(self):
        make_asset(self.owner, self.program)
        services.update_rewards(
            self.owner, self.program, currency="USD", reward_terms="", tiers={"low": (1, 2)}
        )
        services.delete_program(self.owner, self.program)
        self.assertFalse(Program.objects.exists())
        self.assertFalse(ScopeAsset.objects.exists() or RewardTier.objects.exists())
        self.assertEqual(self.new_audit(), ["program.deleted"])
        self.assertEqual(AuditLog.objects.latest("id").target_id, str(self.program.pk))

    def test_other_organization_refused(self):
        with self.assertRaises(PermissionDenied):
            services.delete_program(self.other_owner, self.program)
        self.assertTrue(Program.objects.exists())
