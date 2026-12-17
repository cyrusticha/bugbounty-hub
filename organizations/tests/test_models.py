"""Database-level rules: these hold even when the services and forms are bypassed."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase

from accounts.tests.helpers import make_user
from organizations.models import Organization, OrganizationMembership, normalize_website


def make_org(name="Acme Security", slug=None, **extra):
    extra.setdefault("description", "We build things.")
    return Organization.objects.create(name=name, slug=slug or name.lower().replace(" ", "-"), **extra)


class OrganizationModelTests(TestCase):
    def test_name_unique_ignoring_case_in_database(self):
        make_org("Acme Security", slug="acme")
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_org("ACME security", slug="acme-2")

    def test_name_uniqueness_reported_by_validation(self):
        make_org("Acme Security", slug="acme")
        other = Organization(name="acme SECURITY", slug="acme-2", description="x")
        with self.assertRaises(ValidationError) as caught:
            other.full_clean()
        self.assertIn("An organization with this name already exists.", str(caught.exception))

    def test_raw_update_cannot_bypass_name_uniqueness(self):
        make_org("Acme Security", slug="acme")
        other = make_org("Other", slug="other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Organization.objects.filter(pk=other.pk).update(name="aCmE sEcUrItY")

    def test_slug_unique(self):
        make_org("One", slug="same")
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_org("Two", slug="same")

    def test_empty_name_description_and_slug_refused_by_database(self):
        org = make_org()
        for field in ("name", "description", "slug"):
            with self.subTest(field=field), self.assertRaises(IntegrityError), transaction.atomic():
                Organization.objects.filter(pk=org.pk).update(**{field: ""})

    def test_whitespace_only_name_refused(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_org("   ", slug="blank")

    def test_database_refuses_non_web_website(self):
        org = make_org()
        for bad in ("javascript:alert(1)", "ftp://files.example", "data:text/html,x", "//evil.example"):
            with self.subTest(bad=bad), self.assertRaises(IntegrityError), transaction.atomic():
                Organization.objects.filter(pk=org.pk).update(website=bad)

    def test_model_validation_refuses_non_web_website(self):
        org = Organization(name="X", slug="x", description="d", website="ftp://files.example")
        with self.assertRaises(ValidationError):
            org.full_clean()

    def test_save_normalises(self):
        org = make_org("  Padded  ", slug="padded", description="  text  ", website=" HTTPS://Acme.example ")
        org.refresh_from_db()
        self.assertEqual((org.name, org.description, org.website), ("Padded", "text", "https://Acme.example"))

    def test_normalize_website_leaves_other_values_alone(self):
        self.assertEqual(normalize_website(""), "")
        self.assertEqual(normalize_website(None), "")
        self.assertEqual(normalize_website("FTP://x"), "FTP://x")
        self.assertEqual(normalize_website("Http://x"), "http://x")

    def test_new_organization_is_not_suspended(self):
        self.assertFalse(make_org().is_suspended)
        self.assertEqual(str(make_org("Named", slug="named")), "Named")


class MembershipModelTests(TestCase):
    def setUp(self):
        self.alice = make_user()
        self.bob = make_user(email="bob@example.com", display_name="Bob")
        self.org_a = make_org("Org A", slug="org-a")
        self.org_b = make_org("Org B", slug="org-b")

    def own(self, user, org):
        return OrganizationMembership.objects.create(user=user, organization=org, role="owner")

    def test_one_owner_per_organization(self):
        self.own(self.alice, self.org_a)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.own(self.bob, self.org_a)

    def test_one_owned_organization_per_user(self):
        self.own(self.alice, self.org_a)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.own(self.alice, self.org_b)

    def test_one_membership_per_user_and_organization(self):
        membership = self.own(self.alice, self.org_a)
        # With only the owner role, the owner constraints also refuse this; the
        # pair constraint becomes the main guard once a Member role is added.
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMembership.objects.create(
                user=self.alice, organization=self.org_a, role=membership.role
            )

    def test_only_owner_role_allowed(self):
        membership = self.own(self.alice, self.org_a)
        for bad in ("member", "admin", ""):
            with self.subTest(role=bad), self.assertRaises(IntegrityError), transaction.atomic():
                OrganizationMembership.objects.filter(pk=membership.pk).update(role=bad)

    def test_linked_records_cannot_be_deleted(self):
        self.own(self.alice, self.org_a)
        with self.assertRaises(ProtectedError):
            self.org_a.delete()
        with self.assertRaises(ProtectedError):
            self.alice.delete()

    def test_str(self):
        self.assertEqual(str(self.own(self.alice, self.org_a)), "Alice (Owner) in Org A")
