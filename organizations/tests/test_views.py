"""Pages: who can reach what, and what a submitted form can and cannot change."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from accounts.tests.helpers import PASSWORD, make_user
from audit.models import AuditLog
from organizations.models import Organization, OrganizationMembership
from organizations.services import create_organization

CREATE = reverse("organizations:create")
OVERVIEW = reverse("organizations:overview")
PROFILE = reverse("organizations:profile")
LOGIN = reverse("accounts:login")
FORM = {"name": "New Org", "description": "We test things.", "website": "https://new.example"}


class Actors(TestCase):
    """Visitor, researcher without an organization, owner A, owner B, administrator."""

    def setUp(self):
        self.researcher = make_user(email="res@example.com", display_name="Researcher")
        self.owner_a = make_user(email="a@example.com", display_name="Owner A")
        self.owner_b = make_user(email="b@example.com", display_name="Owner B")
        self.org_a = create_organization(self.owner_a, name="Org A", description="About A")
        self.org_b = create_organization(self.owner_b, name="Org B", description="About B")
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )

    @staticmethod
    def send(client, method, url):
        return client.post(url, FORM) if method == "post" else client.get(url)

    def client_for(self, user):
        client = Client()
        if user is not None:
            client.force_login(user)
        return client


class AccessMatrixTests(Actors):
    def test_visitor_is_sent_to_sign_in_everywhere(self):
        for url in (CREATE, OVERVIEW, PROFILE):
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    response = self.send(self.client, method, url)
                    self.assertRedirects(response, f"{LOGIN}?next={url}", fetch_redirect_response=False)
        self.assertEqual(Organization.objects.count(), 2)

    def test_administrator_gets_403_everywhere(self):
        client = self.client_for(self.admin)
        for url in (CREATE, OVERVIEW, PROFILE):
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    self.assertEqual(self.send(client, method, url).status_code, 403)
        self.assertEqual(Organization.objects.count(), 2)
        self.assertFalse(OrganizationMembership.objects.filter(user=self.admin).exists())

    def test_researcher_without_organization(self):
        client = self.client_for(self.researcher)
        self.assertEqual(client.get(CREATE).status_code, 200)
        for url in (OVERVIEW, PROFILE):
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    self.assertRedirects(self.send(client, method, url), CREATE)
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.name, "Org A")

    def test_owner_reaches_own_pages_and_is_redirected_from_create(self):
        client = self.client_for(self.owner_a)
        self.assertContains(client.get(OVERVIEW), "About A")
        self.assertContains(client.get(PROFILE), 'value="Org A"')
        response = client.get(CREATE, follow=True)
        self.assertRedirects(response, OVERVIEW)
        self.assertContains(response, "You already own an organization.")
        response = client.post(CREATE, {**FORM, "name": "Second Org"})
        self.assertRedirects(response, OVERVIEW)
        self.assertFalse(Organization.objects.filter(name="Second Org").exists())

    def test_each_owner_only_ever_sees_their_own_organization(self):
        for owner, mine, theirs in (
            (self.owner_a, "About A", "About B"),
            (self.owner_b, "About B", "About A"),
        ):
            client = self.client_for(owner)
            for url in (OVERVIEW, PROFILE):
                with self.subTest(owner=owner.email, url=url):
                    response = client.get(url)
                    self.assertContains(response, mine)
                    self.assertNotContains(response, theirs)

    def test_owner_cannot_reach_another_organization_through_parameters(self):
        client = self.client_for(self.owner_b)
        for extra in ({"pk": self.org_a.pk}, {"organization": self.org_a.pk}, {"slug": self.org_a.slug}):
            with self.subTest(extra=extra):
                client.post(f"{PROFILE}?pk={self.org_a.pk}", {**FORM, "name": "Hijack", **extra})
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.name, "Org A")
        self.assertEqual(Organization.objects.get(pk=self.org_b.pk).name, "Hijack")

    def test_suspended_researcher_loses_access(self):
        client = self.client_for(self.owner_a)
        self.owner_a.is_active = False
        self.owner_a.save()
        response = client.get(OVERVIEW)
        self.assertRedirects(response, f"{LOGIN}?next={OVERVIEW}", fetch_redirect_response=False)


class CreatePageTests(Actors):
    def test_create_success(self):
        client = self.client_for(self.researcher)
        response = client.post(CREATE, FORM, follow=True)
        self.assertRedirects(response, OVERVIEW)
        self.assertContains(response, "Your organization has been created.")
        org = Organization.objects.get(name="New Org")
        self.assertTrue(
            OrganizationMembership.objects.filter(
                user=self.researcher, organization=org, role="owner"
            ).exists()
        )
        self.assertEqual(
            AuditLog.objects.filter(action="organization.created", actor=self.researcher).count(), 1
        )

    def test_form_cannot_set_protected_fields(self):
        client = self.client_for(self.researcher)
        client.post(
            CREATE,
            {
                **FORM,
                "slug": "chosen",
                "is_suspended": "on",
                "user": self.owner_a.pk,
                "role": "member",
                "id": 999,
            },
        )
        org = Organization.objects.get(name="New Org")
        self.assertEqual(org.slug, "new-org")
        self.assertFalse(org.is_suspended)
        self.assertNotEqual(org.pk, 999)
        membership = OrganizationMembership.objects.get(organization=org)
        self.assertEqual((membership.user, membership.role), (self.researcher, "owner"))

    def test_validation_errors(self):
        client = self.client_for(self.researcher)
        cases = [
            ({"name": "   "}, "This field is required."),
            ({"description": "  "}, "This field is required."),
            ({"name": "org a"}, "An organization with this name already exists."),
            ({"name": "x" * 121}, "at most 120 characters"),
            ({"description": "x" * 2001}, "at most 2000 characters"),
            ({"website": "javascript:alert(1)"}, "Enter a valid URL."),
            ({"website": "ftp://files.example"}, "Enter a valid URL."),
        ]
        for change, message in cases:
            with self.subTest(change=change):
                response = client.post(CREATE, {**FORM, **change})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, message)
        self.assertFalse(OrganizationMembership.objects.filter(user=self.researcher).exists())

    def test_website_without_scheme_becomes_https(self):
        self.client_for(self.researcher).post(CREATE, {**FORM, "website": "new.example"})
        self.assertEqual(Organization.objects.get(name="New Org").website, "https://new.example")

    def test_csrf_token_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.researcher)
        self.assertEqual(client.post(CREATE, FORM).status_code, 403)
        self.assertFalse(Organization.objects.filter(name="New Org").exists())


class ProfilePageTests(Actors):
    def test_update_success_and_audit(self):
        client = self.client_for(self.owner_a)
        baseline = AuditLog.objects.latest("id").id
        response = client.post(PROFILE, {**FORM, "name": "Org A Renamed"}, follow=True)
        self.assertRedirects(response, PROFILE)
        self.assertContains(response, "Organization profile saved.")
        self.org_a.refresh_from_db()
        self.assertEqual((self.org_a.name, self.org_a.slug), ("Org A Renamed", "org-a"))
        self.assertEqual(AuditLog.objects.filter(id__gt=baseline, action="organization.updated").count(), 1)

    def test_unchanged_save_reports_no_changes(self):
        client = self.client_for(self.owner_a)
        baseline = AuditLog.objects.latest("id").id
        response = client.post(
            PROFILE, {"name": "Org A", "description": "About A", "website": ""}, follow=True
        )
        self.assertContains(response, "No changes to save.")
        self.assertFalse(AuditLog.objects.filter(id__gt=baseline).exists())

    def test_rename_to_taken_name_shows_error(self):
        response = self.client_for(self.owner_a).post(PROFILE, {**FORM, "name": "ORG B"})
        self.assertContains(response, "An organization with this name already exists.")
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.name, "Org A")

    def test_form_cannot_set_protected_fields(self):
        self.client_for(self.owner_a).post(PROFILE, {**FORM, "slug": "chosen", "is_suspended": "on"})
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.slug, "org-a")
        self.assertFalse(self.org_a.is_suspended)

    def test_csrf_token_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner_a)
        self.assertEqual(client.post(PROFILE, FORM).status_code, 403)
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.name, "Org A")


class OutputEscapingTests(Actors):
    def test_user_text_is_shown_as_text(self):
        client = self.client_for(self.researcher)
        client.post(
            CREATE,
            {
                "name": "<script>alert(1)</script>",
                "description": 'Line one\n<img src=x onerror="alert(2)">',
                "website": "https://x.example/?a=<b>",
            },
        )
        response = client.get(OVERVIEW)
        body = response.content.decode()
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertNotIn("<img src=x", body)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertIn("Line one<br>", body)
        self.assertIn('rel="noopener noreferrer nofollow"', body)


class NavigationTests(Actors):
    def nav(self, user):
        client = self.client_for(user)
        return client.get(reverse("core:home")).content.decode()

    def test_visitor_sees_no_organization_links(self):
        body = self.nav(None)
        self.assertNotIn(CREATE, body)
        self.assertNotIn(OVERVIEW + '"', body)

    def test_researcher_sees_create_link(self):
        body = self.nav(self.researcher)
        self.assertIn(f'href="{CREATE}"', body)
        self.assertNotIn('data-bs-toggle="dropdown"', body)

    def test_owner_sees_organization_menu(self):
        body = self.nav(self.owner_a)
        self.assertIn('data-bs-toggle="dropdown"', body)
        self.assertIn(f'href="{OVERVIEW}"', body)
        self.assertIn(f'href="{PROFILE}"', body)
        self.assertNotIn(f'href="{CREATE}"', body)

    def test_administrator_sees_neither(self):
        body = self.nav(self.admin)
        self.assertNotIn(f'href="{CREATE}"', body)
        # No Organization menu (administrators have their own Administration menu).
        self.assertNotIn('aria-expanded="false">Organization</a>', body)
        self.assertNotIn(f'href="{OVERVIEW}"', body)

    def test_current_page_marked(self):
        body = self.client_for(self.owner_a).get(PROFILE).content.decode()
        self.assertIn(f'aria-current="page"\n                       href="{PROFILE}"', body)

    def test_menu_costs_no_query_for_visitors(self):
        # The sign-in page has no content queries, so this measures the menu alone.
        # (The home page now shows live numbers; see the next test.)
        with self.assertNumQueries(0):
            self.client.get(reverse("accounts:login"))

    def test_landing_page_query_count_is_fixed(self):
        # Programs, organizations, reports and the newest programs: 4 queries,
        # however much data exists.
        with self.assertNumQueries(4):
            self.client.get(reverse("core:home"))


class ServiceRefusalTests(Actors):
    """A form can pass and the service still refuse (for example a simultaneous
    duplicate). The page then shows the error instead of crashing."""

    def test_create_page_shows_service_error(self):
        with mock.patch("organizations.views.create_organization", side_effect=ValidationError("Refused.")):
            response = self.client_for(self.researcher).post(CREATE, FORM)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Refused.")

    def test_profile_page_shows_service_error(self):
        with mock.patch("organizations.views.update_organization", side_effect=ValidationError("Refused.")):
            response = self.client_for(self.owner_a).post(PROFILE, FORM)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Refused.")


class DevelopmentAdminTests(Actors):
    def test_organization_admin_is_read_only(self):
        client = self.client_for(self.admin)
        change = reverse("admin:organizations_organization_change", args=[self.org_a.pk])
        response = client.get(change)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Org A")
        self.assertNotContains(response, 'name="_save"')
        self.assertEqual(client.get(reverse("admin:organizations_organization_add")).status_code, 403)
        delete = reverse("admin:organizations_organization_delete", args=[self.org_a.pk])
        self.assertEqual(client.post(delete, {"post": "yes"}).status_code, 403)
        client.post(change, {"name": "Changed", "description": "x"})
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.name, "Org A")

    def test_membership_admin_is_read_only(self):
        client = self.client_for(self.admin)
        membership = OrganizationMembership.objects.get(organization=self.org_a)
        self.assertEqual(
            client.get(reverse("admin:organizations_organizationmembership_changelist")).status_code, 200
        )
        self.assertEqual(
            client.get(reverse("admin:organizations_organizationmembership_add")).status_code, 403
        )
        delete = reverse("admin:organizations_organizationmembership_delete", args=[membership.pk])
        self.assertEqual(client.post(delete, {"post": "yes"}).status_code, 403)
        self.assertTrue(OrganizationMembership.objects.filter(pk=membership.pk).exists())
