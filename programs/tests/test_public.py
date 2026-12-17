"""Public directory and program page (FR-PROG-06, FR-PROG-07, D1, D7, FR-PROG-11)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.tests.helpers import PASSWORD, make_user
from organizations.models import Organization
from programs import services
from programs.models import Program

from .helpers import make_asset, make_owner, make_program

DIRECTORY = reverse("programs:directory")


def published(owner, title, *, asset_type="domain", identifier=None, currency="USD", tiers=None, **rules):
    program = make_program(owner, title=title)
    make_asset(owner, program, asset_type=asset_type, identifier=identifier or f"{program.slug}.example")
    services.update_rules(owner, program, exclusions="DoS.", testing_rules="No scanners.", **rules)
    if tiers is not None or currency != "USD":
        services.update_rewards(owner, program, currency=currency, reward_terms="", tiers=tiers or {})
    program.refresh_from_db()
    return services.publish(owner, program, expected_status="draft")


def set_status(owner, program, status):
    return services.change_status(owner, program, new_status=status, expected_status=program.status)


class Base(TestCase):
    def setUp(self):
        self.owner, self.org = make_owner()
        self.shop = published(self.owner, "Shop Web", tiers={"critical": (100_000, 500_000)})
        self.api = published(
            self.owner,
            "Partner API",
            asset_type="api",
            currency="XAF",
            tiers={"high": (5_000_000, 10_000_000)},
        )
        self.paused = set_status(self.owner, published(self.owner, "Paused Portal"), "paused")
        self.closed = set_status(self.owner, published(self.owner, "Closed Legacy"), "closed")
        self.draft = make_program(self.owner, title="Secret Draft")

    def titles(self, **params):
        response = self.client.get(DIRECTORY, params)
        self.assertEqual(response.status_code, 200)
        return [program.title for program in response.context["page"]]


class DirectoryTests(Base):
    def test_lists_published_and_paused_only(self):
        self.assertEqual(self.titles(), ["Partner API", "Shop Web", "Paused Portal"])
        page = self.client.get(DIRECTORY)
        self.assertContains(page, "Paused: not accepting new reports")
        self.assertNotContains(page, "Secret Draft")
        self.assertNotContains(page, "Closed Legacy")

    def test_suspended_program_or_organization_hidden(self):
        Program.objects.filter(pk=self.shop.pk).update(is_suspended=True)
        self.assertNotIn("Shop Web", self.titles())
        Organization.objects.filter(pk=self.org.pk).update(is_suspended=True)
        self.assertEqual(self.titles(), [])

    def test_search(self):
        self.assertEqual(self.titles(q="partner"), ["Partner API"])
        self.assertEqual(self.titles(q="find bugs"), ["Partner API", "Shop Web", "Paused Portal"])  # summary
        self.assertEqual(self.titles(q="acme security"), ["Partner API", "Shop Web", "Paused Portal"])  # org
        self.assertEqual(self.titles(q="secret"), [])

    def test_filters(self):
        self.assertEqual(self.titles(asset_type="api"), ["Partner API"])
        self.assertEqual(self.titles(rewards="yes"), ["Partner API", "Shop Web"])
        self.assertEqual(self.titles(rewards="no"), ["Paused Portal"])
        self.assertEqual(self.titles(currency="XAF"), ["Partner API"])
        self.assertEqual(self.titles(currency="USD", min_reward="5000"), ["Shop Web"])
        self.assertEqual(self.titles(currency="USD", min_reward="5000.01"), [])
        self.assertEqual(self.titles(currency="XAF", min_reward="100000"), ["Partner API"])

    def test_retired_asset_type_does_not_match(self):
        asset = self.api.assets.get()
        make_asset(self.owner, self.api, identifier="backup.example")
        services.retire_asset(self.owner, asset)
        self.assertEqual(self.titles(asset_type="api"), [])

    def test_invalid_filters_show_errors_not_500(self):
        response = self.client.get(DIRECTORY, {"min_reward": "100"})
        self.assertContains(response, "Choose a currency to compare reward amounts.")
        response = self.client.get(DIRECTORY, {"currency": "XAF", "min_reward": "10.50"})
        self.assertContains(response, "XAF amounts must be whole numbers.")
        for params in ({"asset_type": "printer"}, {"min_reward": "abc"}, {"page": "999"}, {"page": "x"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(DIRECTORY, params).status_code, 200)

    def test_reward_display(self):
        page = self.client.get(DIRECTORY)
        self.assertContains(page, "Rewards up to <strong>5,000.00 USD</strong>", html=False)
        self.assertContains(page, "100,000 XAF")
        self.assertContains(page, "No monetary reward ranges listed")

    def test_pagination_keeps_filters(self):
        for number in range(21):
            published(self.owner, f"Bulk {number:02d}")
        first = self.client.get(DIRECTORY, {"q": "bulk"})
        self.assertEqual(len(first.context["page"]), 20)
        self.assertContains(first, "q=bulk&amp;page=2")
        second = self.client.get(DIRECTORY, {"q": "bulk", "page": 2})
        self.assertEqual(len(second.context["page"]), 1)

    def test_text_is_escaped(self):
        published(self.owner, "<script>alert(1)</script>")
        page = self.client.get(DIRECTORY)
        self.assertNotContains(page, "<script>alert(1)</script>")
        self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;")


class ProgramPageTests(Base):
    def url(self, program):
        return reverse("programs:detail", args=[program.slug])

    def test_published_page_shows_everything(self):
        services.update_rules(
            self.owner, self.shop, eligibility="Adults only.", safe_harbor="We will not sue."
        )
        make_asset(self.owner, self.shop, identifier="admin.shop.example", in_scope=False, notes="Internal")
        page = self.client.get(self.url(self.shop))
        for text in (
            "Shop Web",
            "shop-web.example",
            "Explicitly out of scope",
            "admin.shop.example",
            "DoS.",
            "No scanners.",
            "Coordinated disclosure.",
            "Adults only.",
            "We will not sue.",
            "Critical",
            "1,000.00 USD",
            "5,000.00 USD",
            "Authorized testing only",
            "Revision 3",
        ):
            with self.subTest(text=text):
                self.assertContains(page, text)

    def test_paused_and_closed_banners(self):
        self.assertContains(self.client.get(self.url(self.paused)), "not accepting new reports")
        self.assertContains(self.client.get(self.url(self.closed)), "no longer accepts reports")

    def test_draft_and_suspended_give_404_to_everyone(self):
        Program.objects.filter(pk=self.shop.pk).update(is_suspended=True)
        researcher = make_user(email="r@example.com", display_name="R")
        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="A"
        )
        for user in (None, researcher, self.owner, admin):
            if user:
                self.client.force_login(user)
            for program in (self.draft, self.shop):
                with self.subTest(user=user, program=program.title):
                    self.assertEqual(self.client.get(self.url(program)).status_code, 404)

    def test_owner_preview_shows_draft_and_suspended(self):
        self.client.force_login(self.owner)
        self.assertContains(
            self.client.get(reverse("programs:preview", args=[self.draft.slug])), "Secret Draft"
        )

    def test_public_pages_need_no_sign_in(self):
        for url in (DIRECTORY, self.url(self.shop), reverse("core:home")):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_navigation_link(self):
        self.assertContains(self.client.get(reverse("core:home")), DIRECTORY)
