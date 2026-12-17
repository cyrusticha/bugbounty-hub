"""Organization names are unique regardless of capitalisation, in every alphabet.

SQLite's lower() and NOCASE only fold A-Z, so the rule is enforced by a unique
constraint on name_key, a Unicode caseless-match key set on every save.
"""

import unicodedata

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from accounts.tests.helpers import make_user
from audit.models import AuditLog
from organizations.models import Organization, organization_name_key
from organizations.services import create_organization, update_organization

DUPLICATE = "An organization with this name already exists."
NFD_ECOLE = unicodedata.normalize("NFD", "École")  # "E" followed by a separate accent mark

# (existing name, attempted name): each pair must be refused.
SAME_NAME_PAIRS = [
    ("Acme Security", "ACME SECURITY"),  # ordinary A-Z case
    ("acme", "AcMe"),
    ("ÄCME", "äcme"),  # accented capital vs lowercase: SQLite alone misses these
    ("Ärzte Ohne Grenzen", "ärzte ohne grenzen"),
    ("École Sécurité", "ÉCOLE SÉCURITÉ"),
    ("Straße", "STRASSE"),  # German sharp s folds to "ss"
    ("ΣΟΦΙΑ", "σοφια"),  # Greek
    ("Безопасность", "БЕЗОПАСНОСТЬ"),  # Cyrillic
    ("École", NFD_ECOLE),  # same letter typed as one character or as two
    ("ACME", "ＡＣＭＥ"),  # full-width letters
]

DIFFERENT_NAMES = [("Acme", "Acne"), ("Résumé Labs", "Resume Labs"), ("Ärzte", "Arzte")]


def new_org(name, n=[0]):  # noqa: B006  (counter for unique slugs in direct creates)
    n[0] += 1
    return Organization.objects.create(name=name, slug=f"org-{n[0]}", description="d")


class NameKeyTests(TestCase):
    def test_pairs_share_a_key(self):
        for first, second in SAME_NAME_PAIRS:
            with self.subTest(first=first, second=second):
                self.assertEqual(organization_name_key(first), organization_name_key(second))

    def test_different_names_have_different_keys(self):
        # Accents are part of the name: "Résumé" and "Resume" are different organizations.
        for first, second in DIFFERENT_NAMES:
            with self.subTest(first=first, second=second):
                self.assertNotEqual(organization_name_key(first), organization_name_key(second))

    def test_key_examples(self):
        self.assertEqual(organization_name_key("  ÄCME Labs "), "äcme labs")
        self.assertEqual(organization_name_key("Straße"), "strasse")
        self.assertEqual(organization_name_key("ＡＣＭＥ"), "acme")

    def test_original_name_is_kept_for_display(self):
        org = new_org("  ÄCME Labs  ")
        org.refresh_from_db()
        self.assertEqual(org.name, "ÄCME Labs")
        self.assertEqual(org.name_key, "äcme labs")
        self.assertEqual(str(org), "ÄCME Labs")


class DatabaseEnforcementTests(TestCase):
    """Saves that skip forms and services entirely: the database must still refuse."""

    def test_database_refuses_every_pair(self):
        for first, second in SAME_NAME_PAIRS:
            with self.subTest(first=first, second=second):
                existing = new_org(first)
                with self.assertRaises(IntegrityError), transaction.atomic():
                    new_org(second)
                existing.delete()  # no membership, so allowed; keeps each pair independent

    def test_raw_key_update_cannot_create_duplicate(self):
        new_org("ÄCME")
        other = new_org("Other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Organization.objects.filter(pk=other.pk).update(name_key=organization_name_key("äcme"))

    def test_empty_key_refused(self):
        org = new_org("Acme")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Organization.objects.filter(pk=org.pk).update(name_key="")

    def test_bulk_create_without_key_refused(self):
        """bulk_create skips save(), so no key is computed; the check constraint refuses it."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            Organization.objects.bulk_create([Organization(name="Bulk", slug="bulk", description="d")])

    def test_ascii_raw_name_update_still_caught(self):
        new_org("Acme")
        other = new_org("Other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Organization.objects.filter(pk=other.pk).update(name="ACME")

    def test_model_validation_reports_duplicate(self):
        new_org("ÄCME")
        with self.assertRaisesMessage(ValidationError, DUPLICATE):
            Organization(name="äcme", slug="x", description="d").full_clean()

    def test_different_names_allowed(self):
        for first, second in DIFFERENT_NAMES:
            with self.subTest(first=first, second=second):
                new_org(first)
                new_org(second)


class ServiceAndPageTests(TestCase):
    def setUp(self):
        self.alice = make_user()
        self.bob = make_user(email="bob@example.com", display_name="Bob")
        self.org = create_organization(self.alice, name="ÄCME Labs", description="d")

    def test_service_refuses_accented_duplicate(self):
        with self.assertRaisesMessage(ValidationError, DUPLICATE):
            create_organization(self.bob, name="äcme labs", description="d")
        self.assertEqual(Organization.objects.count(), 1)
        self.assertFalse(self.bob.memberships.exists())

    def test_create_page_shows_error_at_name_field(self):
        client = Client()
        client.force_login(self.bob)
        response = client.post(
            reverse("organizations:create"), {"name": "ÄCME LABS", "description": "d", "website": ""}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].errors["name"], [DUPLICATE])
        self.assertEqual(Organization.objects.count(), 1)

    def test_owner_can_change_capitalisation_of_own_name(self):
        org, changed = update_organization(self.alice, self.org, name="äcme labs", description="d")
        self.assertTrue(changed)
        org.refresh_from_db()
        self.assertEqual((org.name, org.name_key), ("äcme labs", "äcme labs"))
        self.assertEqual(AuditLog.objects.filter(action="organization.updated").count(), 1)

    def test_profile_page_allows_own_name_in_new_case(self):
        client = Client()
        client.force_login(self.alice)
        response = client.post(
            reverse("organizations:profile"), {"name": "ÄCME LABS", "description": "d", "website": ""}
        )
        self.assertRedirects(response, reverse("organizations:profile"))
        self.org.refresh_from_db()
        self.assertEqual(self.org.name, "ÄCME LABS")

    def test_rename_onto_another_organization_refused(self):
        other = create_organization(self.bob, name="Straße GmbH", description="d")
        with self.assertRaisesMessage(ValidationError, DUPLICATE):
            update_organization(self.bob, other, name="äcme LABS", description="d")
        other.refresh_from_db()
        self.assertEqual(other.name, "Straße GmbH")

    def test_rename_updates_key_and_frees_old_name(self):
        update_organization(self.alice, self.org, name="Nouvelle École", description="d")
        self.org.refresh_from_db()
        self.assertEqual(self.org.name_key, "nouvelle école")
        create_organization(self.bob, name="äcme labs", description="d")  # old name is free again


class MigrationTests(TransactionTestCase):
    """Migration 0002 fills keys for organizations created before it existed."""

    before = [("organizations", "0001_initial")]
    after = [("organizations", "0002_organization_name_key")]

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def tearDown(self):
        self.migrate(executor_leaf_nodes())

    def test_existing_rows_get_keys(self):
        old_apps = self.migrate(self.before)
        OldOrganization = old_apps.get_model("organizations", "Organization")
        OldOrganization.objects.create(name="ÄCME", slug="acme", description="d")
        OldOrganization.objects.create(name="Straße", slug="strasse", description="d")
        new_apps = self.migrate(self.after)
        NewOrganization = new_apps.get_model("organizations", "Organization")
        keys = dict(NewOrganization.objects.values_list("slug", "name_key"))
        self.assertEqual(keys, {"acme": "äcme", "strasse": "strasse"})
        NewOrganization.objects.all().delete()

    def test_existing_clash_stops_migration_with_ids(self):
        old_apps = self.migrate(self.before)
        OldOrganization = old_apps.get_model("organizations", "Organization")
        first = OldOrganization.objects.create(name="ÄCME", slug="one", description="d")
        second = OldOrganization.objects.create(name="äcme", slug="two", description="d")
        with self.assertRaisesMessage(RuntimeError, f"[[{first.pk}, {second.pk}]]"):
            self.migrate(self.after)
        OldOrganization.objects.all().delete()


def executor_leaf_nodes():
    executor = MigrationExecutor(connection)
    return executor.loader.graph.leaf_nodes()


class OwnCapitalisationChangeRegressionTests(TestCase):
    """Owner review, 15 December 2026: create "ÄCME", have a second researcher be
    refused "äcme", then rename the first organization "ÄCME" -> "äcme".
    The rename must succeed; the other researcher must still be refused."""

    def setUp(self):
        self.owner = make_user(email="owner@example.com", display_name="Owner")
        self.other = make_user(email="other@example.com", display_name="Other")
        self.org = create_organization(self.owner, name="ÄCME", description="First org")
        with self.assertRaisesMessage(ValidationError, DUPLICATE):
            create_organization(self.other, name="äcme", description="Dup")

    def assert_renamed(self, expected):
        self.org.refresh_from_db()
        self.assertEqual(self.org.name, expected)
        self.assertEqual(self.org.name_key, "äcme")
        self.assertEqual(self.org.slug, "acme")
        self.assertEqual(AuditLog.objects.filter(action="organization.updated").count(), 1)

    def test_service_allows_own_capitalisation_change(self):
        _, changed = update_organization(self.owner, self.org, name="äcme", description="First org")
        self.assertTrue(changed)
        self.assert_renamed("äcme")

    def test_service_allows_accent_typed_as_separate_mark(self):
        update_organization(
            self.owner, self.org, name=unicodedata.normalize("NFD", "äCmE"), description="First org"
        )
        self.assert_renamed(unicodedata.normalize("NFD", "äCmE"))

    def test_profile_page_allows_own_capitalisation_change(self):
        client = Client()
        client.force_login(self.owner)
        response = client.post(
            reverse("organizations:profile"),
            {"name": "äcme", "description": "First org", "website": ""},
            follow=True,
        )
        self.assertRedirects(response, reverse("organizations:profile"))
        self.assertContains(response, "Organization profile saved.")
        self.assertNotContains(response, DUPLICATE)
        self.assert_renamed("äcme")

    def test_other_researcher_still_refused_after_rename(self):
        update_organization(self.owner, self.org, name="äcme", description="First org")
        for name in ("ÄCME", "äcme", unicodedata.normalize("NFD", "Äcme")):
            with self.subTest(name=name), self.assertRaisesMessage(ValidationError, DUPLICATE):
                create_organization(self.other, name=name, description="Dup")
        self.assertEqual(Organization.objects.count(), 1)

    def test_owner_of_another_organization_cannot_take_the_name(self):
        second = create_organization(self.other, name="Beta", description="d")
        client = Client()
        client.force_login(self.other)
        response = client.post(
            reverse("organizations:profile"), {"name": "äCmE", "description": "d", "website": ""}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].errors["name"], [DUPLICATE])
        with self.assertRaisesMessage(ValidationError, DUPLICATE):
            update_organization(self.other, second, name="äcme", description="d")
        second.refresh_from_db()
        self.assertEqual(second.name, "Beta")
