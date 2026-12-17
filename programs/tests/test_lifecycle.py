"""Publishing, status changes, revisions and retiring (Stage 2b-2).

Covers Stage 2 decision 1 (lifecycle), D2 (slug fixed on publish), D4 (assets
of published programs are retired, never deleted), D5 (checklist kept while
Published), D12 (revisions immutable), D13 (what revisions contain) and D14
(retiring is permanent), through services, pages and direct SQL.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditLog
from programs import services
from programs.models import ProgramRevision, ProgramRevisionImmutableError, ScopeAsset

from .helpers import make_asset, make_owner, make_program

REVISION_IMMUTABLE = "Program revisions cannot be changed or deleted."


def make_ready(owner, title="Acme Web"):
    """A draft that meets the publish checklist."""
    program = make_program(owner, title=title)
    make_asset(owner, program)
    services.update_rules(owner, program, exclusions="Denial of service.", testing_rules="No scanners.")
    program.refresh_from_db()
    return program


def publish(owner, program):
    return services.publish(owner, program, expected_status=program.status)


class Base(TestCase):
    def setUp(self):
        self.owner, self.org = make_owner()
        self.other_owner, _ = make_owner(email="other@example.com", org_name="Other Org")
        self.program = make_ready(self.owner)
        self.baseline = AuditLog.objects.order_by("-id").values_list("id", flat=True).first() or 0

    def audit(self):
        return list(
            AuditLog.objects.filter(id__gt=self.baseline).order_by("id").values_list("action", "summary")
        )


class PublishTests(Base):
    def test_checklist_lists_everything_missing(self):
        empty = make_program(self.owner, title="Empty")
        services.update_rules(self.owner, empty, disclosure_policy="")
        empty.refresh_from_db()
        keys = [key for key, _ in services.publish_checklist(empty)]
        self.assertEqual(keys, ["scope", "exclusions", "testing_rules", "disclosure_policy"])
        with self.assertRaises(ValidationError) as caught:
            publish(self.owner, empty)
        self.assertEqual(len(caught.exception.messages), 4)
        empty.refresh_from_db()
        self.assertTrue(empty.is_draft)

    def test_out_of_scope_or_retired_assets_do_not_count(self):
        program = make_program(self.owner, title="Only exclusions")
        make_asset(self.owner, program, in_scope=False)
        services.update_rules(self.owner, program, exclusions="x", testing_rules="y")
        program.refresh_from_db()
        self.assertEqual([k for k, _ in services.publish_checklist(program)], ["scope"])

    def test_publish_creates_revision_1_and_audits(self):
        program = publish(self.owner, self.program)
        self.assertEqual((program.status, program.current_revision), ("published", 1))
        self.assertIsNotNone(program.published_at)
        revision = program.revisions.get()
        self.assertEqual((revision.number, revision.created_by), (1, self.owner))
        self.assertEqual([a["identifier"] for a in revision.snapshot["assets"]], ["app.acme.example"])
        self.assertEqual(self.audit(), [("program.published", "Program published (revision 1)")])

    def test_slug_fixed_after_publish(self):
        program = publish(self.owner, self.program)
        program, _ = services.update_details(
            self.owner, program, title="Renamed", summary="s", description="d"
        )
        self.assertEqual((program.title, program.slug), ("Renamed", "acme-web"))

    def test_stale_or_repeated_publish_refused(self):
        with self.assertRaisesMessage(ValidationError, "changed since you opened"):
            services.publish(self.owner, self.program, expected_status="published")
        publish(self.owner, self.program)
        with self.assertRaisesMessage(ValidationError, "changed since you opened"):
            services.publish(self.owner, self.program, expected_status="draft")
        self.assertEqual(ProgramRevision.objects.count(), 1)

    def test_other_owner_and_admin_refused(self):
        with self.assertRaises(PermissionDenied):
            publish(self.other_owner, self.program)
        self.program.refresh_from_db()
        self.assertTrue(self.program.is_draft)


class StatusTests(Base):
    def setUp(self):
        super().setUp()
        self.program = publish(self.owner, self.program)

    def change(self, new_status):
        self.program = services.change_status(
            self.owner, self.program, new_status=new_status, expected_status=self.program.status
        )
        return self.program

    def test_pause_resume_close(self):
        self.change("paused")
        self.change("published")
        self.change("paused")
        self.change("closed")
        summaries = [summary for action, summary in self.audit() if action == "program.status_changed"]
        self.assertEqual(
            summaries,
            [
                "Program status changed from Published to Paused",
                "Program status changed from Paused to Published",
                "Program status changed from Published to Paused",
                "Program status changed from Paused to Closed",
            ],
        )
        self.assertEqual(self.program.current_revision, 1)  # status is not part of revisions (D13)

    def test_disallowed_transitions(self):
        for target in ("draft", "published"):
            with self.subTest(target=target), self.assertRaisesMessage(ValidationError, "not allowed"):
                self.change(target)
        self.change("closed")
        for target in ("draft", "published", "paused", "closed"):
            with self.subTest(target=target), self.assertRaises(ValidationError):
                self.change(target)

    def test_resume_rechecks_checklist(self):
        self.change("paused")
        services.update_rules(self.owner, self.program, testing_rules="")  # allowed while Paused (D5)
        with self.assertRaisesMessage(ValidationError, "Fill in the testing rules."):
            self.change("published")
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, "paused")

    def test_closed_is_read_only_everywhere(self):
        self.change("closed")
        asset = self.program.assets.get()
        calls = [
            lambda: services.update_details(
                self.owner, self.program, title="x", summary="s", description="d"
            ),
            lambda: services.update_rules(self.owner, self.program, exclusions="x"),
            lambda: services.update_rewards(
                self.owner, self.program, currency="EUR", reward_terms="", tiers={}
            ),
            lambda: make_asset(self.owner, self.program, identifier="new.example"),
            lambda: services.update_asset(self.owner, asset, asset_type="url", identifier="x", in_scope=True),
            lambda: services.retire_asset(self.owner, asset),
        ]
        for call in calls:
            with (
                self.subTest(call=call),
                self.assertRaisesMessage(ValidationError, services.CLOSED_READ_ONLY),
            ):
                call()

    def test_stale_status_change_refused(self):
        with self.assertRaisesMessage(ValidationError, "changed since you opened"):
            services.change_status(self.owner, self.program, new_status="closed", expected_status="paused")


class RevisionTests(Base):
    def setUp(self):
        super().setUp()
        self.program = publish(self.owner, self.program)
        self.asset = self.program.assets.get()

    def number(self):
        self.program.refresh_from_db()
        return self.program.current_revision

    def test_each_relied_on_change_creates_one_revision(self):
        changes = [
            lambda: services.update_rules(self.owner, self.program, eligibility="Adults only."),
            lambda: services.update_rewards(
                self.owner,
                self.program,
                currency="USD",
                reward_terms="Paid on fix",
                tiers={"low": (100, 500)},
            ),
            lambda: make_asset(self.owner, self.program, identifier="api.acme.example"),
            lambda: services.update_asset(
                self.owner, self.asset, asset_type="domain", identifier="www.acme.example", in_scope=True
            ),
            lambda: services.update_asset(
                self.owner,
                self.asset,
                asset_type="domain",
                identifier="www.acme.example",
                in_scope=True,
                notes="Production",
            ),
        ]
        for expected, change in enumerate(changes, start=2):
            with self.subTest(revision=expected):
                change()
                self.assertEqual(self.number(), expected)
        latest = self.program.revisions.first().snapshot
        self.assertEqual(latest["eligibility"], "Adults only.")
        self.assertEqual(
            latest["reward_tiers"], [{"severity": "low", "min_amount_minor": 100, "max_amount_minor": 500}]
        )
        self.assertEqual(
            sorted(a["identifier"] for a in latest["assets"]), ["api.acme.example", "www.acme.example"]
        )

    def test_details_and_no_op_changes_create_no_revision(self):
        """FR-PROG-15 / D13."""
        services.update_details(self.owner, self.program, title="New title", summary="New", description="New")
        services.update_rules(self.owner, self.program, exclusions=self.program.exclusions)
        self.assertEqual(self.number(), 1)
        snapshot = self.program.revisions.get().snapshot
        for excluded in ("title", "summary", "description", "status", "program_type"):
            self.assertNotIn(excluded, snapshot)

    def test_old_revision_keeps_its_content(self):
        services.update_rules(self.owner, self.program, exclusions="Changed.")
        first = self.program.revisions.get(number=1)
        self.assertEqual(first.snapshot["exclusions"], "Denial of service.")

    def test_published_program_keeps_checklist(self):
        """D5: refused while Published, nothing saved, no revision."""
        with self.assertRaisesMessage(ValidationError, "must keep this"):
            services.update_rules(self.owner, self.program, exclusions="")
        with self.assertRaisesMessage(ValidationError, "must keep this"):
            services.update_asset(
                self.owner, self.asset, asset_type="domain", identifier=self.asset.identifier, in_scope=False
            )
        with self.assertRaisesMessage(ValidationError, "must keep this"):
            services.retire_asset(self.owner, self.asset)
        self.program.refresh_from_db()
        self.asset.refresh_from_db()
        self.assertEqual(
            (self.program.exclusions, self.asset.in_scope, self.asset.is_retired),
            ("Denial of service.", True, False),
        )
        self.assertEqual(self.number(), 1)


class RetireTests(Base):
    def setUp(self):
        super().setUp()
        self.spare = make_asset(self.owner, self.program, identifier="api.acme.example")
        self.program = publish(self.owner, self.program)

    def test_retire_is_permanent_and_revisioned(self):
        asset = services.retire_asset(self.owner, self.spare)
        self.assertTrue(asset.is_retired)
        self.assertIsNotNone(asset.retired_at)
        self.program.refresh_from_db()
        self.assertEqual(self.program.current_revision, 2)
        retired = [a for a in self.program.revisions.first().snapshot["assets"] if a["id"] == asset.pk]
        self.assertTrue(retired[0]["is_retired"])
        for call in (
            lambda: services.retire_asset(self.owner, asset),
            lambda: services.update_asset(self.owner, asset, asset_type="url", identifier="x", in_scope=True),
            lambda: services.delete_asset(self.owner, asset),
        ):
            with (
                self.subTest(call=call),
                self.assertRaisesMessage(ValidationError, "Retired assets cannot be changed"),
            ):
                call()

    def test_identifier_can_be_added_again_after_retiring(self):
        services.retire_asset(self.owner, self.spare)
        again = make_asset(self.owner, self.program, identifier="api.acme.example")
        self.assertFalse(again.is_retired)
        self.assertEqual(ScopeAsset.objects.filter(identifier="api.acme.example").count(), 2)

    def test_published_assets_cannot_be_deleted(self):
        with self.assertRaisesMessage(ValidationError, services.ASSET_DELETE_PUBLISHED):
            services.delete_asset(self.owner, self.spare)
        self.assertTrue(ScopeAsset.objects.filter(pk=self.spare.pk).exists())

    def test_draft_assets_cannot_be_retired(self):
        draft = make_program(self.owner, title="Draft")
        asset = make_asset(self.owner, draft)
        with self.assertRaisesMessage(ValidationError, services.RETIRE_DRAFT):
            services.retire_asset(self.owner, asset)

    def test_retired_asset_hidden_from_public_page(self):
        services.retire_asset(self.owner, self.spare)
        page = self.client.get(reverse("programs:detail", args=[self.program.slug]))
        self.assertNotContains(page, "api.acme.example")
        self.assertContains(page, "app.acme.example")


class RevisionImmutabilityTests(Base):
    """D12: through the model, bulk operations and direct SQL."""

    def setUp(self):
        super().setUp()
        self.program = publish(self.owner, self.program)
        self.revision = self.program.revisions.get()

    def test_application_paths_refused(self):
        self.revision.snapshot = {}
        for call in (
            self.revision.save,
            self.revision.delete,
            lambda: ProgramRevision.objects.filter(pk=self.revision.pk).update(number=5),
            lambda: ProgramRevision.objects.all().delete(),
            lambda: ProgramRevision.objects.bulk_update([self.revision], ["snapshot"]),
            lambda: ProgramRevision.objects.update_or_create(pk=self.revision.pk, defaults={"number": 2}),
        ):
            with (
                self.subTest(call=call),
                self.assertRaisesMessage(ProgramRevisionImmutableError, REVISION_IMMUTABLE),
            ):
                call()
        self.revision.refresh_from_db()
        self.assertNotEqual(self.revision.snapshot, {})

    def test_raw_sql_refused(self):
        for sql in (
            "UPDATE programs_programrevision SET snapshot = '{}' WHERE id = %s",
            "UPDATE programs_programrevision SET number = number WHERE id = %s",
            "DELETE FROM programs_programrevision WHERE id = %s",
        ):
            with self.subTest(sql=sql), self.assertRaisesMessage(IntegrityError, REVISION_IMMUTABLE):
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(sql, [self.revision.pk])
        self.assertTrue(ProgramRevision.objects.filter(pk=self.revision.pk).exists())

    def test_database_rules(self):
        for values in ({"number": 1}, {"number": 0}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                ProgramRevision.objects.create(
                    program=self.program, snapshot={}, created_by=self.owner, **values
                )

    def test_triggers_exist(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                "AND tbl_name = 'programs_programrevision'"
            )
            names = {row[0] for row in cursor.fetchall()}
        self.assertEqual(names, {"programs_revision_no_update", "programs_revision_no_delete"})

    def test_admin_read_only(self):
        from django.contrib.auth import get_user_model

        from accounts.tests.helpers import PASSWORD

        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="R"
        )
        self.client.force_login(admin)
        change = self.client.get(reverse("admin:programs_programrevision_change", args=[self.revision.pk]))
        self.assertEqual(change.status_code, 200)
        self.assertNotContains(change, 'name="_save"')
        delete = reverse("admin:programs_programrevision_delete", args=[self.revision.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)


class OwnerPagesTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)
        self.status_url = reverse("programs:edit_status", args=[self.program.slug])

    def post_status(self, action, **extra):
        self.program.refresh_from_db()
        data = {"action": action, "expected_status": self.program.status, **extra}
        return self.client.post(self.status_url, data, follow=True)

    def test_full_owner_journey(self):
        page = self.client.get(self.status_url)
        self.assertContains(page, "all present")
        self.assertContains(self.post_status("publish"), "Program published")
        scope = self.client.get(reverse("programs:edit_scope", args=[self.program.slug]))
        self.assertContains(scope, "Retire")
        self.assertNotContains(
            scope, reverse("programs:delete_asset", args=[self.program.slug, self.program.assets.get().pk])
        )
        rules = self.client.post(
            reverse("programs:edit_rules", args=[self.program.slug]),
            {"exclusions": "New", "testing_rules": "No scanners.", "disclosure_policy": "Ours"},
            follow=True,
        )
        self.assertContains(rules, "Changes saved as revision 2.")
        self.assertContains(self.post_status("paused"), "Program is now Paused.")
        self.assertContains(self.post_status("published"), "Program is now Published.")
        refused = self.post_status("closed")
        self.assertContains(refused, "Tick the box")
        self.assertContains(self.post_status("closed", confirm_close="yes"), "Program is now Closed.")
        self.assertContains(self.client.get(self.status_url), "Revision 2")

    def test_retire_page(self):
        spare = make_asset(self.owner, self.program, identifier="api.acme.example")
        self.post_status("publish")
        url = reverse("programs:retire_asset", args=[self.program.slug, spare.pk])
        self.assertContains(self.client.get(url), "permanent")
        self.assertContains(self.client.post(url, follow=True), "Asset retired permanently")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_preview_for_draft(self):
        page = self.client.get(reverse("programs:preview", args=[self.program.slug]))
        self.assertContains(page, "Preview")
        self.assertContains(page, "app.acme.example")
        other = self.client_class()
        other.force_login(self.other_owner)
        self.assertEqual(other.get(reverse("programs:preview", args=[self.program.slug])).status_code, 404)

    def test_other_owner_cannot_change_status(self):
        other = self.client_class()
        other.force_login(self.other_owner)
        response = other.post(self.status_url, {"action": "publish", "expected_status": "draft"})
        self.assertEqual(response.status_code, 404)
        self.program.refresh_from_db()
        self.assertTrue(self.program.is_draft)

    def test_unknown_action_and_stale_form(self):
        self.assertContains(self.post_status("explode"), "Unknown action.")
        response = self.client.post(
            self.status_url, {"action": "publish", "expected_status": "paused"}, follow=True
        )
        self.assertContains(response, "changed since you opened")
        self.program.refresh_from_db()
        self.assertTrue(self.program.is_draft)


class EdgeCaseTests(Base):
    def test_record_revision_skips_identical_snapshot(self):
        program = publish(self.owner, self.program)
        self.assertIsNone(services.record_revision(program, self.owner))
        self.assertEqual(program.revisions.count(), 1)

    def test_draft_gets_no_revision(self):
        self.assertIsNone(services.record_revision(self.program, self.owner))
        self.assertFalse(self.program.revisions.exists())

    def test_publish_refuses_non_draft_even_with_matching_status(self):
        program = publish(self.owner, self.program)
        with self.assertRaisesMessage(ValidationError, "Only draft programs can be published."):
            services.publish(self.owner, program, expected_status="published")

    def test_unchanged_edit_page_says_so(self):
        self.client.force_login(self.owner)
        publish(self.owner, self.program)
        self.program.refresh_from_db()
        response = self.client.post(
            reverse("programs:edit_rules", args=[self.program.slug]),
            {
                "exclusions": self.program.exclusions,
                "testing_rules": self.program.testing_rules,
                "disclosure_policy": self.program.disclosure_policy,
            },
            follow=True,
        )
        self.assertContains(response, "No changes to save.")
