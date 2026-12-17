"""The shared helpers in core.permissions and core.context_processors."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase

from accounts.tests.helpers import PASSWORD, make_user
from core.context_processors import OrganizationNav, navigation
from core.permissions import is_platform_admin, owned_organization, user_organization_ids
from organizations.services import create_organization


class PermissionHelperTests(TestCase):
    def setUp(self):
        self.alice = make_user()
        self.bob = make_user(email="bob@example.com", display_name="Bob")
        self.org = create_organization(self.alice, name="Org A", description="d")
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )

    def test_is_platform_admin(self):
        self.assertTrue(is_platform_admin(self.admin))
        self.assertTrue(is_platform_admin(make_user(email="s@example.com", display_name="S", is_staff=True)))
        self.assertFalse(is_platform_admin(self.alice))
        self.assertFalse(is_platform_admin(AnonymousUser()))

    def test_user_organization_ids(self):
        self.assertEqual(user_organization_ids(self.alice), [self.org.pk])
        self.assertEqual(user_organization_ids(self.bob), [])
        self.assertEqual(user_organization_ids(AnonymousUser()), [])

    def test_owned_organization(self):
        self.assertEqual(owned_organization(self.alice), self.org)
        self.assertIsNone(owned_organization(self.bob))
        self.assertIsNone(owned_organization(AnonymousUser()))

    def test_navigation_values(self):
        self.assertEqual(OrganizationNav(self.alice).organization, self.org)
        self.assertFalse(OrganizationNav(self.alice).can_create)
        self.assertTrue(OrganizationNav(self.bob).can_create)
        self.assertIsNone(OrganizationNav(self.admin).organization)
        self.assertFalse(OrganizationNav(self.admin).can_create)
        self.assertFalse(OrganizationNav(AnonymousUser()).can_create)

    def test_navigation_is_lazy_and_cached(self):
        nav = OrganizationNav(self.alice)
        with self.assertNumQueries(1):
            first = nav.organization
            second = nav.organization
            can_create = nav.can_create
        self.assertIs(first, second)
        self.assertFalse(can_create)

    def test_context_processor_without_user(self):
        self.assertEqual(navigation(RequestFactory().get("/")), {})
