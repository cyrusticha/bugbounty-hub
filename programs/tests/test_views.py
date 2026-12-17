"""Owner pages: who can reach them, what forms accept, and what they cannot change."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from accounts.tests.helpers import PASSWORD, make_user
from programs.models import Program, RewardTier, ScopeAsset

from .helpers import force_closed, force_published, force_retired, make_asset, make_owner, make_program

LOGIN = reverse("accounts:login")


def program_urls(program, asset):
    slug = program.slug
    return [
        reverse("programs:edit_details", args=[slug]),
        reverse("programs:edit_rules", args=[slug]),
        reverse("programs:edit_scope", args=[slug]),
        reverse("programs:edit_rewards", args=[slug]),
        reverse("programs:edit_asset", args=[slug, asset.pk]),
        reverse("programs:delete_asset", args=[slug, asset.pk]),
        reverse("programs:delete", args=[slug]),
    ]


class Actors(TestCase):
    def setUp(self):
        self.owner, self.org = make_owner()
        self.other_owner, self.other_org = make_owner(email="other@example.com", org_name="Other Org")
        self.researcher = make_user(email="res@example.com", display_name="Researcher")
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.program = make_program(self.owner)
        self.asset = make_asset(self.owner, self.program)

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def all_urls(self):
        return [
            reverse("programs:manage"),
            reverse("programs:create"),
            *program_urls(self.program, self.asset),
        ]


class AccessTests(Actors):
    def test_visitor_sent_to_sign_in(self):
        for url in self.all_urls():
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    response = getattr(self.client, method)(url)
                    self.assertRedirects(response, f"{LOGIN}?next={url}", fetch_redirect_response=False)

    def test_administrator_gets_403(self):
        client = self.client_for(self.admin)
        for url in self.all_urls():
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    self.assertEqual(getattr(client, method)(url).status_code, 403)

    def test_researcher_without_organization_sent_to_create_organization(self):
        client = self.client_for(self.researcher)
        for url in self.all_urls():
            with self.subTest(url=url):
                self.assertRedirects(
                    client.get(url), reverse("organizations:create"), fetch_redirect_response=False
                )

    def test_other_organization_gets_404_and_changes_nothing(self):
        client = self.client_for(self.other_owner)
        for url in program_urls(self.program, self.asset):
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    response = getattr(client, method)(url, {"title": "Hijack", "identifier": "evil.example"})
                    self.assertEqual(response.status_code, 404)
        self.program.refresh_from_db()
        self.assertEqual(self.program.title, "Acme Web")
        self.assertTrue(ScopeAsset.objects.filter(pk=self.asset.pk, identifier="app.acme.example").exists())

    def test_asset_of_another_program_gives_404(self):
        mine = make_program(self.owner, title="Second")
        url = reverse("programs:edit_asset", args=[mine.slug, self.asset.pk])
        self.assertEqual(self.client_for(self.owner).get(url).status_code, 404)

    def test_owner_reaches_every_page(self):
        client = self.client_for(self.owner)
        for url in self.all_urls():
            with self.subTest(url=url):
                self.assertEqual(client.get(url).status_code, 200)


class OwnerFlowTests(Actors):
    def setUp(self):
        super().setUp()
        self.client = self.client_for(self.owner)

    def test_list_and_navigation(self):
        response = self.client.get(reverse("programs:manage"))
        self.assertContains(response, "Acme Web")
        self.assertContains(response, "Draft")
        self.assertContains(response, reverse("programs:manage"))  # nav link
        overview = self.client.get(reverse("organizations:overview"))
        self.assertContains(overview, "Manage programs")
        self.assertContains(overview, reverse("programs:edit_details", args=[self.program.slug]))

    def test_create_ignores_forged_fields(self):
        response = self.client.post(
            reverse("programs:create"),
            {
                "title": "Mobile App",
                "summary": "Our app",
                "description": "Details",
                "status": "published",
                "slug": "forged",
                "organization": self.other_org.pk,
                "published_at": "2026-01-01",
                "current_revision": 5,
                "is_suspended": "on",
            },
        )
        program = Program.objects.get(title="Mobile App")
        self.assertRedirects(response, reverse("programs:edit_rules", args=[program.slug]))
        self.assertEqual(
            (
                program.status,
                program.slug,
                program.organization,
                program.current_revision,
                program.is_suspended,
            ),
            ("draft", "mobile-app", self.org, 0, False),
        )

    def test_create_requires_fields(self):
        response = self.client.post(
            reverse("programs:create"), {"title": " ", "summary": "", "description": ""}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Program.objects.count(), 1)

    def test_details_title_change_moves_to_new_address(self):
        url = reverse("programs:edit_details", args=[self.program.slug])
        response = self.client.post(url, {"title": "Acme Portal", "summary": "s", "description": "d"})
        self.assertRedirects(response, reverse("programs:edit_details", args=["acme-portal"]))
        response = self.client.post(
            reverse("programs:edit_details", args=["acme-portal"]),
            {"title": "Acme Portal", "summary": "s", "description": "d"},
            follow=True,
        )
        self.assertContains(response, "No changes to save.")

    def test_rules_save(self):
        url = reverse("programs:edit_rules", args=[self.program.slug])
        self.assertContains(self.client.get(url), "Coordinated disclosure.")
        self.assertContains(self.client.get(url), "not legal advice")
        response = self.client.post(
            url,
            {
                "exclusions": "DoS",
                "testing_rules": "No scanners",
                "disclosure_policy": "Ours",
                "eligibility": "",
            },
            follow=True,
        )
        self.assertContains(response, "Changes saved.")
        self.program.refresh_from_db()
        self.assertEqual((self.program.exclusions, self.program.disclosure_policy), ("DoS", "Ours"))

    def test_scope_add_edit_delete(self):
        url = reverse("programs:edit_scope", args=[self.program.slug])
        response = self.client.post(
            url, {"asset_type": "url", "identifier": "https://acme.example/api", "in_scope": "on"}
        )
        self.assertRedirects(response, url)
        duplicate = self.client.post(url, {"asset_type": "domain", "identifier": "app.acme.example"})
        self.assertContains(duplicate, "already has an active asset with this identifier")
        asset = ScopeAsset.objects.get(identifier="https://acme.example/api")
        edit = reverse("programs:edit_asset", args=[self.program.slug, asset.pk])
        self.client.post(edit, {"asset_type": "api", "identifier": "api.acme.example", "notes": "v2"})
        asset.refresh_from_db()
        self.assertEqual((asset.asset_type, asset.in_scope, asset.notes), ("api", False, "v2"))
        self.client.post(reverse("programs:delete_asset", args=[self.program.slug, asset.pk]))
        self.assertFalse(ScopeAsset.objects.filter(pk=asset.pk).exists())

    def test_retired_asset_has_no_controls_and_cannot_be_reached(self):
        force_retired(self.asset)
        response = self.client.get(reverse("programs:edit_scope", args=[self.program.slug]))
        self.assertContains(response, "Retired")
        self.assertNotContains(
            response, reverse("programs:edit_asset", args=[self.program.slug, self.asset.pk])
        )
        self.assertNotContains(response, "eactivate")
        for name in ("programs:edit_asset", "programs:delete_asset"):
            url = reverse(name, args=[self.program.slug, self.asset.pk])
            self.assertEqual(self.client.post(url, {"identifier": "x"}).status_code, 404)

    def test_rewards_usd_cents(self):
        url = reverse("programs:edit_rewards", args=[self.program.slug])
        response = self.client.post(
            url,
            {"reward_currency": "USD", "low_min": "10.50", "low_max": "1500", "reward_terms": ""},
            follow=True,
        )
        self.assertContains(response, "10.50 USD")
        self.assertContains(response, "1,500.00 USD")
        tier = RewardTier.objects.get(program=self.program)
        self.assertEqual((tier.min_amount_minor, tier.max_amount_minor, tier.currency), (1050, 150000, "USD"))
        self.assertContains(self.client.get(url), 'value="10.50"')

    def test_rewards_xaf_whole_units(self):
        url = reverse("programs:edit_rewards", args=[self.program.slug])
        response = self.client.post(url, {"reward_currency": "XAF", "low_min": "10.50", "low_max": "100"})
        self.assertContains(response, "XAF amounts must be whole numbers.")
        self.assertFalse(RewardTier.objects.exists())
        response = self.client.post(
            url, {"reward_currency": "XAF", "low_min": "1500", "low_max": "25000"}, follow=True
        )
        self.assertContains(response, "1,500 XAF")
        self.assertContains(self.client.get(url), 'value="1500"')

    def test_rewards_form_errors(self):
        url = reverse("programs:edit_rewards", args=[self.program.slug])
        cases = [
            ({"low_min": "10"}, "Enter both a minimum and a maximum"),
            ({"low_min": "10", "low_max": "5"}, "minimum cannot be more than the maximum"),
            ({"low_min": "1.005", "low_max": "5"}, "decimal places"),
            ({"low_min": "-1", "low_max": "5"}, "greater than or equal to 0"),
            ({"low_min": "0", "low_max": "10000000000"}, "less than or equal to"),
        ]
        for data, message in cases:
            with self.subTest(data=data):
                self.assertContains(self.client.post(url, {"reward_currency": "USD", **data}), message)
        self.assertFalse(RewardTier.objects.exists())

    def test_switch_to_xaf_with_cents_shows_error(self):
        url = reverse("programs:edit_rewards", args=[self.program.slug])
        self.client.post(url, {"reward_currency": "USD", "low_min": "10.50", "low_max": "20"})
        response = self.client.post(url, {"reward_currency": "XAF", "low_min": "10.50", "low_max": "20"})
        self.assertContains(response, "XAF amounts must be whole numbers.")
        self.program.refresh_from_db()
        self.assertEqual(self.program.reward_currency, "USD")

    def test_delete_draft_program(self):
        response = self.client.post(reverse("programs:delete", args=[self.program.slug]))
        self.assertRedirects(response, reverse("programs:manage"))
        self.assertFalse(Program.objects.exists())

    def test_closed_program_pages_are_read_only(self):
        force_closed(self.program)
        url = reverse("programs:edit_details", args=[self.program.slug])
        page = self.client.get(url)
        self.assertContains(page, "read-only")
        self.assertNotContains(page, "Save details")
        self.assertNotContains(page, "Delete draft program")
        self.client.post(url, {"title": "Changed", "summary": "s", "description": "d"})
        self.client.post(reverse("programs:delete", args=[self.program.slug]))
        self.client.post(reverse("programs:delete_asset", args=[self.program.slug, self.asset.pk]))
        scope = self.client.post(
            reverse("programs:edit_scope", args=[self.program.slug]), {"asset_type": "url", "identifier": "x"}
        )
        self.assertEqual(scope.status_code, 200)
        self.program.refresh_from_db()
        self.assertEqual(self.program.title, "Acme Web")
        self.assertEqual(ScopeAsset.objects.filter(program=self.program).count(), 1)
        self.assertTrue(Program.objects.filter(pk=self.program.pk).exists())

    def test_service_refusal_shown_on_delete(self):
        force_published(self.program)
        response = self.client.post(reverse("programs:delete", args=[self.program.slug]), follow=True)
        self.assertContains(response, "Only draft programs can be deleted")


class ServiceRefusalTests(Actors):
    """A refusal from a service is shown on the page and nothing is saved."""

    def setUp(self):
        super().setUp()
        self.client = self.client_for(self.owner)

    def test_each_form_shows_service_error(self):
        slug = self.program.slug
        cases = [
            (
                "create_program",
                reverse("programs:create"),
                {"title": "T", "summary": "s", "description": "d"},
            ),
            (
                "update_details",
                reverse("programs:edit_details", args=[slug]),
                {"title": "T", "summary": "s", "description": "d"},
            ),
            ("update_rules", reverse("programs:edit_rules", args=[slug]), {"exclusions": "x"}),
            (
                "add_asset",
                reverse("programs:edit_scope", args=[slug]),
                {"asset_type": "url", "identifier": "x"},
            ),
            (
                "update_asset",
                reverse("programs:edit_asset", args=[slug, self.asset.pk]),
                {"asset_type": "url", "identifier": "x"},
            ),
            ("update_rewards", reverse("programs:edit_rewards", args=[slug]), {"reward_currency": "USD"}),
        ]
        for name, url, data in cases:
            with (
                self.subTest(service=name),
                mock.patch(
                    f"programs.services.{name}",
                    side_effect=ValidationError({"identifier": ["Refused here."]}),
                ),
            ):
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Refused here.")
        self.assertEqual(Program.objects.count(), 1)

    def test_asset_delete_refusal_shown(self):
        with mock.patch("programs.services.delete_asset", side_effect=ValidationError("Refused here.")):
            response = self.client.post(
                reverse("programs:delete_asset", args=[self.program.slug, self.asset.pk]), follow=True
            )
        self.assertContains(response, "Refused here.")

    def test_referenced_asset_form_locks_type_and_identifier(self):
        with mock.patch("programs.services.asset_is_referenced", return_value=True):
            response = self.client.get(
                reverse("programs:edit_asset", args=[self.program.slug, self.asset.pk])
            )
        self.assertContains(response, "Locked: a report uses this asset.", count=2)

    def test_unknown_currency_refused_by_form(self):
        response = self.client.post(
            reverse("programs:edit_rewards", args=[self.program.slug]),
            {"reward_currency": "GBP", "low_min": "1", "low_max": "2"},
        )
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(RewardTier.objects.exists())


class DevelopmentAdminTests(Actors):
    def test_program_and_category_admin_are_read_only(self):
        client = self.client_for(self.admin)
        RewardTier.objects.create(
            program=self.program, severity="low", currency="USD", min_amount_minor=1, max_amount_minor=2
        )
        for model, pk in (("program", self.program.pk), ("vulnerabilitycategory", 1)):
            with self.subTest(model=model):
                change = client.get(reverse(f"admin:programs_{model}_change", args=[pk]))
                self.assertEqual(change.status_code, 200)
                self.assertNotContains(change, 'name="_save"')
                self.assertEqual(client.get(reverse(f"admin:programs_{model}_changelist")).status_code, 200)
                self.assertEqual(client.get(reverse(f"admin:programs_{model}_add")).status_code, 403)
                delete = reverse(f"admin:programs_{model}_delete", args=[pk])
                self.assertEqual(client.post(delete, {"post": "yes"}).status_code, 403)
        self.assertTrue(Program.objects.filter(pk=self.program.pk).exists())
