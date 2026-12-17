from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.test import RequestFactory, TestCase

from accounts.tests.helpers import PASSWORD, make_user
from audit.models import AuditLog
from organizations.models import Organization, OrganizationMembership
from organizations.services import create_organization, unique_slug, update_organization

DETAILS = {"name": "Acme Security", "description": "We build safe things.", "website": "https://acme.example"}
AUDIT_FIELDS = ("action", "target_type", "target_id", "summary")


def request():
    return RequestFactory().post("/", REMOTE_ADDR="127.0.0.1")


class CreateOrganizationTests(TestCase):
    def setUp(self):
        self.alice = make_user()

    def test_creates_organization_owner_membership_and_one_audit_entry(self):
        org = create_organization(self.alice, **DETAILS, request=request())
        self.assertEqual(org.slug, "acme-security")
        membership = OrganizationMembership.objects.get()
        self.assertEqual(
            (membership.user, membership.organization, membership.role), (self.alice, org, "owner")
        )
        entry = AuditLog.objects.get(action="organization.created")
        self.assertEqual(entry.actor, self.alice)
        self.assertEqual((entry.target_type, entry.target_id), ("organizations.organization", str(org.pk)))
        self.assertEqual(entry.ip_address, "127.0.0.1")
        self.assertEqual(entry.summary, "Organization created")

    def test_audit_entries_hold_no_organization_details(self):
        org = create_organization(self.alice, **DETAILS, request=request())
        update_organization(
            self.alice, org, name="Renamed Org", description="New text", website="", request=request()
        )
        for entry in AuditLog.objects.all():
            for field in AUDIT_FIELDS:
                for text in (*DETAILS.values(), "Renamed Org", "New text", self.alice.email):
                    self.assertNotIn(text, getattr(entry, field))

    def test_slug_gets_number_when_taken(self):
        first = create_organization(self.alice, **DETAILS)
        bob = make_user(email="bob@example.com", display_name="Bob")
        second = create_organization(bob, name="Acme-Security!", description="d")
        self.assertEqual((first.slug, second.slug), ("acme-security", "acme-security-2"))
        self.assertEqual(unique_slug("Acme Security"), "acme-security-3")

    def test_slug_fallback_for_names_without_latin_letters(self):
        org = create_organization(self.alice, name="Безопасность", description="d")
        self.assertEqual(org.slug, "organization")

    def test_slug_length_limited(self):
        org = create_organization(self.alice, name="x" * 120, description="d")
        self.assertEqual(org.slug, "x" * 120)

    def test_second_organization_refused(self):
        create_organization(self.alice, **DETAILS)
        with self.assertRaisesMessage(ValidationError, "You already own an organization."):
            create_organization(self.alice, name="Other", description="d")
        self.assertEqual(Organization.objects.count(), 1)

    def test_administrator_refused(self):
        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        staff = make_user(email="staff@example.com", display_name="Staff", is_staff=True)
        for user in (admin, staff):
            with self.subTest(user=user.email), self.assertRaises(PermissionDenied):
                create_organization(user, **DETAILS)
        self.assertFalse(Organization.objects.exists())
        self.assertFalse(AuditLog.objects.filter(action="organization.created").exists())

    def test_inactive_user_refused(self):
        self.alice.is_active = False
        self.alice.save()
        with self.assertRaises(PermissionDenied):
            create_organization(self.alice, **DETAILS)

    def test_duplicate_name_refused_ignoring_case(self):
        create_organization(self.alice, **DETAILS)
        bob = make_user(email="bob@example.com", display_name="Bob")
        with self.assertRaisesMessage(ValidationError, "An organization with this name already exists."):
            create_organization(bob, name="ACME SECURITY", description="d")
        self.assertFalse(OrganizationMembership.objects.filter(user=bob).exists())

    def test_invalid_website_refused(self):
        with self.assertRaises(ValidationError):
            create_organization(self.alice, name="X", description="d", website="javascript:alert(1)")
        self.assertFalse(Organization.objects.exists())

    def test_failed_audit_write_saves_nothing(self):
        with (
            mock.patch("organizations.services.record_event", side_effect=RuntimeError("audit down")),
            self.assertRaises(RuntimeError),
        ):
            create_organization(self.alice, **DETAILS)
        self.assertFalse(Organization.objects.exists())
        self.assertFalse(OrganizationMembership.objects.exists())

    def test_failed_membership_saves_nothing(self):
        with (
            mock.patch.object(OrganizationMembership.objects, "create", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            create_organization(self.alice, **DETAILS)
        self.assertFalse(Organization.objects.exists())
        self.assertFalse(AuditLog.objects.filter(action="organization.created").exists())

    def test_database_refusal_becomes_form_error_and_saves_nothing(self):
        """Simulates the race the constraints guard against (two simultaneous creates)."""
        with (
            mock.patch.object(OrganizationMembership.objects, "create", side_effect=IntegrityError("race")),
            self.assertRaisesMessage(ValidationError, "could not be saved"),
        ):
            create_organization(self.alice, **DETAILS)
        self.assertFalse(Organization.objects.exists())
        self.assertFalse(AuditLog.objects.exists())


class UpdateOrganizationTests(TestCase):
    def setUp(self):
        self.alice = make_user()
        self.org = create_organization(self.alice, **DETAILS)
        self.baseline = AuditLog.objects.latest("id").id  # audit rows cannot be deleted

    def new_entries(self):
        return AuditLog.objects.filter(id__gt=self.baseline)

    def test_changes_saved_and_audited_once(self):
        org, changed = update_organization(
            self.alice, self.org, name="Acme Labs", description="New", website="", request=request()
        )
        self.assertTrue(changed)
        org.refresh_from_db()
        self.assertEqual((org.name, org.description, org.website), ("Acme Labs", "New", ""))
        self.assertEqual(org.slug, "acme-security")  # the slug never changes
        entry = self.new_entries().get()
        self.assertEqual(
            (entry.action, entry.actor, entry.summary),
            ("organization.updated", self.alice, "Organization profile updated"),
        )

    def test_unchanged_save_writes_nothing(self):
        before = Organization.objects.get().updated_at
        _, changed = update_organization(self.alice, self.org, **DETAILS)
        self.assertFalse(changed)
        _, changed = update_organization(self.alice, self.org, **{**DETAILS, "name": "  Acme Security "})
        self.assertFalse(changed)
        self.assertFalse(self.new_entries().exists())
        self.assertEqual(Organization.objects.get().updated_at, before)

    def test_only_the_owner_can_update(self):
        bob = make_user(email="bob@example.com", display_name="Bob")
        create_organization(bob, name="Bob Org", description="d")
        for user in (bob, make_user(email="carol@example.com", display_name="Carol")):
            with self.subTest(user=user.email), self.assertRaises(PermissionDenied):
                update_organization(user, self.org, name="Hijacked", description="x")
        self.org.refresh_from_db()
        self.assertEqual(self.org.name, "Acme Security")
        self.assertFalse(self.new_entries().filter(action="organization.updated").exists())

    def test_administrator_cannot_update(self):
        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        with self.assertRaises(PermissionDenied):
            update_organization(admin, self.org, name="Hijacked", description="x")

    def test_rename_to_existing_name_refused(self):
        bob = make_user(email="bob@example.com", display_name="Bob")
        create_organization(bob, name="Bob Org", description="d")
        with self.assertRaisesMessage(ValidationError, "already exists"):
            update_organization(self.alice, self.org, name="BOB ORG", description="d")
        self.assertFalse(self.new_entries().filter(action="organization.updated").exists())

    def test_database_refusal_becomes_validation_error(self):
        with (
            mock.patch.object(Organization, "save", side_effect=IntegrityError("race")),
            self.assertRaisesMessage(ValidationError, "could not be saved"),
        ):
            update_organization(self.alice, self.org, name="New name", description="d")
        self.assertFalse(self.new_entries().exists())

    def test_failed_audit_write_rolls_back_update(self):
        with (
            mock.patch("organizations.services.record_event", side_effect=RuntimeError("audit down")),
            self.assertRaises(RuntimeError),
        ):
            update_organization(self.alice, self.org, name="New name", description="d")
        self.org.refresh_from_db()
        self.assertEqual(self.org.name, "Acme Security")
