"""Phase 3 showcase and curated recognition (F23, F27, owner decision D11)."""

from dataclasses import replace
from datetime import date
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.tests_permission_matrix import ADMIN_ONLY, OFF, OWNER_PAGE, USERS, MatrixFixtures
from journey import services as journey
from journey.content import clear_cache, get_content
from reports.tests.helpers import World, move, submitted_report
from showcase import catalogue, services
from showcase.models import RecognitionAward, RecognitionNomination, ShowcaseProfile

MEMBERS = ("login", 200, 200, 200, 200, 403)
LIVE_CONTENT = settings.BASE_DIR / "journey" / "content"


class ShowcaseMixin:
    """Showcase on; the Journey on with the live content (feedback off unless asked)."""

    flags = {}

    def setUp(self):
        super().setUp()
        self._flags = override_settings(
            SHOWCASE_ENABLED=True, JOURNEY_ENABLED=True, JOURNEY_CONTENT_DIR=LIVE_CONTENT, **self.flags
        )
        self._flags.enable()
        self.addCleanup(self._flags.disable)
        self.addCleanup(clear_cache)
        clear_cache()
        cache.clear()


def earn_first_milestone(user):
    """Complete the cases of one case-stamp milestone; returns that milestone."""
    content = get_content()
    milestone = next(m for m in content.milestones if m.kind == "stamp" and not m.is_retired)
    for requirement in milestone.requires:
        journey.complete_case_version(user, content.case(requirement.case))
    return milestone


class SwitchedOnMatrixTests(ShowcaseMixin, MatrixFixtures, TestCase):
    def test_permission_matrix(self):
        ref = self.report.reference
        expected = {
            "showcase:public": (("no-such-token",), OFF),
            "showcase:manage": ((), MEMBERS),
            "showcase:preview": ((), MEMBERS),
            "showcase:nominate": ((ref,), OWNER_PAGE),
            "showcase:admin": ((), ADMIN_ONLY),
        }
        clients = self.clients()
        for name, (args, codes) in expected.items():
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, codes, strict=True):
                with self.subTest(url=name, user=user):
                    self.check(clients[user].get(url), outcome, url)

    def test_marketplace_pages_unchanged(self):
        clients = self.clients()
        for name, (args, codes) in self.matrix().items():
            if codes == OFF:
                continue
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, codes, strict=True):
                with self.subTest(url=name, user=user):
                    self.check(clients[user].get(url), outcome, url)


class ShowcaseTests(ShowcaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.w = World()
        self.alice = self.w.alice
        from django.contrib.auth import get_user_model

        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password="x-Strong-Pass-123", display_name="Root"
        )

    def publish(self, user, **selection):
        services.save_selection(user, **selection)
        return services.publish(user, consent=True)

    def test_private_by_default(self):
        profile = services.profile_for(self.alice)
        self.assertIsNone(profile.pk)
        self.assertFalse(profile.published)
        self.assertFalse(ShowcaseProfile.objects.exists())
        self.client.force_login(self.alice)
        page = self.client.get(reverse("showcase:manage")).content.decode()
        self.assertIn("Private", page)
        self.assertNotIn("/showcase/", page.split("Your privacy")[0].split("Status")[1])

    def test_saving_never_publishes(self):
        milestone = earn_first_milestone(self.alice)
        profile = services.save_selection(
            self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[]
        )
        self.assertFalse(profile.published)
        self.assertIsNone(services.public_showcase(profile.token))
        self.assertEqual(self.client.get(reverse("showcase:public", args=[profile.token])).status_code, 404)

    def test_publish_needs_explicit_consent(self):
        milestone = earn_first_milestone(self.alice)
        services.save_selection(self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[])
        with self.assertRaises(ValidationError):
            services.publish(self.alice, consent=False)
        self.client.force_login(self.alice)
        response = self.client.post(reverse("showcase:manage"), {"action": "publish"})
        self.assertContains(response, "Tick the box")
        self.assertFalse(ShowcaseProfile.objects.get(user=self.alice).published)

    def test_publish_needs_something_selected(self):
        services.save_selection(self.alice, public_name="Alice", milestones=[], recognitions=[])
        with self.assertRaises(ValidationError):
            services.publish(self.alice, consent=True)

    def test_public_page_shows_only_the_selection(self):
        earned = earn_first_milestone(self.alice)
        content = get_content()
        other = next(m for m in content.milestones if m.kind == "stamp" and m.key != earned.key)
        for requirement in other.requires:
            journey.complete_case_version(self.alice, content.case(requirement.case))
        shown = services.award(
            self.admin, self.alice, key="clear-communicator", citation="Clear and careful."
        )
        services.award(self.admin, self.alice, key="scope-steward", citation="Hidden citation text.")
        self.alice.bio = "Private bio text"
        self.alice.save()
        profile = self.publish(
            self.alice, public_name="Alice the Careful", milestones=[earned.key], recognitions=[shown.key]
        )
        visitor = Client()
        response = visitor.get(reverse("showcase:public", args=[profile.token]))
        page = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Alice the Careful", page)
        self.assertIn(earned.title, page)
        self.assertIn("Clear communicator", page)
        self.assertIn("Clear and careful.", page)
        for secret in (
            other.title,
            "Hidden citation text.",
            "Scope steward",
            self.alice.email,
            "Private bio text",
        ):
            self.assertNotIn(secret, page)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn('<meta name="robots" content="noindex, nofollow">', page)
        self.assertIn("fictional", page)

    def test_public_page_never_shows_reports_or_progress(self):
        report = move(self.w.owner, submitted_report(self.alice, self.w.program), "triaging", "accepted")
        milestone = earn_first_milestone(self.alice)
        profile = self.publish(self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[])
        page = Client().get(reverse("showcase:public", args=[profile.token])).content.decode()
        for private in (report.reference, report.title, self.w.org.name, self.w.program.title, "of 1"):
            self.assertNotIn(private, page)

    def test_unpublish_kills_the_old_link_immediately(self):
        milestone = earn_first_milestone(self.alice)
        profile = self.publish(self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[])
        old = profile.token
        self.client.force_login(self.alice)
        self.client.post(reverse("showcase:manage"), {"action": "unpublish"})
        profile.refresh_from_db()
        self.assertFalse(profile.published)
        self.assertIsNone(profile.consented_at)
        self.assertNotEqual(profile.token, old)
        self.assertEqual(Client().get(reverse("showcase:public", args=[old])).status_code, 404)
        self.assertEqual(Client().get(reverse("showcase:public", args=[profile.token])).status_code, 404)

    def test_erase_deletes_settings(self):
        services.save_selection(self.alice, public_name="Alice", milestones=[], recognitions=[])
        self.client.force_login(self.alice)
        self.client.post(reverse("showcase:manage"), {"action": "erase"})
        self.assertFalse(ShowcaseProfile.objects.filter(user=self.alice).exists())

    def test_only_earned_milestones_and_held_awards_can_be_chosen(self):
        locked = get_content().milestones[0]
        with self.assertRaises(ValidationError):
            services.save_selection(self.alice, public_name="A", milestones=[locked.key], recognitions=[])
        with self.assertRaises(ValidationError):
            services.save_selection(
                self.alice, public_name="A", milestones=[], recognitions=["scope-steward"]
            )

    def test_practice_reset_removes_the_milestone_from_the_page(self):
        milestone = earn_first_milestone(self.alice)
        profile = self.publish(self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[])
        journey.reset_practice(self.alice)
        page = Client().get(reverse("showcase:public", args=[profile.token])).content.decode()
        self.assertNotIn(milestone.title, page)

    def test_hidden_journey_hides_practice_items(self):
        milestone = earn_first_milestone(self.alice)
        profile = self.publish(self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[])
        journey.set_preferences(self.alice, hidden=True, celebration="full")
        page = Client().get(reverse("showcase:public", args=[profile.token])).content.decode()
        self.assertNotIn(milestone.title, page)

    def test_revoked_award_disappears(self):
        granted = services.award(self.admin, self.alice, key="clear-communicator", citation="Nice work.")
        profile = self.publish(self.alice, public_name="Alice", milestones=[], recognitions=[granted.key])
        services.revoke(self.admin, granted)
        page = Client().get(reverse("showcase:public", args=[profile.token])).content.decode()
        self.assertNotIn("Nice work.", page)

    def test_retired_recognition_is_kept_but_cannot_be_awarded_again(self):
        granted = services.award(self.admin, self.alice, key="clear-communicator", citation="Kept.")
        retired = replace(catalogue.BY_KEY["clear-communicator"], retired_on=date(2000, 1, 1))
        with mock.patch.dict(catalogue.BY_KEY, {"clear-communicator": retired}):
            profile = self.publish(self.alice, public_name="Alice", milestones=[], recognitions=[granted.key])
            page = Client().get(reverse("showcase:public", args=[profile.token])).content.decode()
            self.assertIn("Kept.", page)
            with self.assertRaises(ValidationError):
                services.award(self.admin, self.w.bob, key="clear-communicator", citation="New.")

    def test_inactive_or_admin_accounts_have_no_public_page(self):
        milestone = earn_first_milestone(self.alice)
        profile = self.publish(self.alice, public_name="Alice", milestones=[milestone.key], recognitions=[])
        self.alice.is_active = False
        self.alice.save()
        self.assertEqual(Client().get(reverse("showcase:public", args=[profile.token])).status_code, 404)
        with self.assertRaises(PermissionDenied):
            services.save_selection(self.admin, public_name="Root", milestones=[], recognitions=[])

    def test_public_text_cannot_carry_an_email_or_report_reference(self):
        with self.assertRaises(ValidationError):
            services.save_selection(
                self.alice, public_name="alice@example.com", milestones=[], recognitions=[]
            )
        with self.assertRaises(ValidationError):
            services.award(
                self.admin, self.alice, key="clear-communicator", citation="Great BB-2026-00005 work"
            )

    def test_preview_is_private_and_matches(self):
        milestone = earn_first_milestone(self.alice)
        services.save_selection(
            self.alice, public_name="Alice P.", milestones=[milestone.key], recognitions=[]
        )
        self.client.force_login(self.alice)
        page = self.client.get(reverse("showcase:preview")).content.decode()
        self.assertIn("Preview", page)
        self.assertIn("Nothing is public until you publish", page)
        self.assertIn(milestone.title, page)
        self.client.force_login(self.w.bob)
        self.assertNotIn("Alice P.", self.client.get(reverse("showcase:preview")).content.decode())

    def test_manage_view_full_flow_with_csrf(self):
        milestone = earn_first_milestone(self.alice)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        self.assertEqual(client.post(reverse("showcase:manage"), {"action": "unpublish"}).status_code, 403)
        self.client.force_login(self.alice)
        self.client.post(
            reverse("showcase:manage"),
            {"public_name": "Alice", "milestones": [milestone.key], "then": "stay"},
        )
        self.client.post(reverse("showcase:manage"), {"action": "publish", "consent": "on"})
        profile = ShowcaseProfile.objects.get(user=self.alice)
        self.assertTrue(profile.published)
        page = self.client.get(reverse("showcase:manage")).content.decode()
        self.assertIn(profile.token, page)
        actions = set(AuditLog.objects.filter(actor=self.alice).values_list("action", flat=True))
        self.assertTrue({services.SAVED, services.PUBLISHED} <= actions)

    def test_published_needs_consent_at_database_level(self):
        from django.db import IntegrityError

        with self.assertRaises(IntegrityError):
            ShowcaseProfile.objects.create(user=self.alice, public_name="A", published=True)


class RecognitionTests(ShowcaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        from django.contrib.auth import get_user_model

        self.w = World()
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password="x-Strong-Pass-123", display_name="Root"
        )
        self.report = move(
            self.w.owner, submitted_report(self.w.alice, self.w.program), "triaging", "accepted"
        )

    def test_owner_nominates_and_reason_stays_private(self):
        self.client.force_login(self.w.owner)
        triage = self.client.get(reverse("reports:triage_detail", args=[self.report.reference]))
        self.assertContains(triage, "Nominate for recognition")
        response = self.client.post(
            reverse("showcase:nominate", args=[self.report.reference]),
            {"key": "clear-communicator", "reason": "PRIVATE-REASON-MARKER"},
        )
        self.assertRedirects(response, reverse("reports:triage_detail", args=[self.report.reference]))
        nomination = RecognitionNomination.objects.get()
        self.assertEqual(nomination.researcher, self.w.alice)
        self.client.force_login(self.w.alice)
        for name in ("showcase:manage", "reports:mine", "dashboards:researcher"):
            self.assertNotContains(self.client.get(reverse(name)), "PRIVATE-REASON-MARKER")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("showcase:admin")), "PRIVATE-REASON-MARKER")

    def test_other_organisation_cannot_nominate(self):
        self.client.force_login(self.w.other_owner)
        url = reverse("showcase:nominate", args=[self.report.reference])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"key": "clear-communicator", "reason": "x"}).status_code, 404)
        self.assertFalse(RecognitionNomination.objects.exists())

    def test_nomination_rules(self):
        services.nominate(self.w.owner, self.report, key="clear-communicator", reason="Good.")
        with self.assertRaises(ValidationError):
            services.nominate(self.w.owner, self.report, key="clear-communicator", reason="Again.")
        with self.assertRaises(ValidationError):
            services.nominate(self.w.owner, self.report, key="steady-learner", reason="Admins only.")
        from reports import services as report_services

        draft = report_services.create_draft(self.w.bob, self.w.program, {"title": "Draft"})
        self.assertFalse(services.can_nominate(self.w.owner, draft))
        self.assertFalse(services.can_nominate(self.w.other_owner, self.report))

    def test_admin_awards_from_nomination(self):
        nomination = services.nominate(self.w.owner, self.report, key="clear-communicator", reason="Good.")
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("showcase:admin"),
            {
                "action": "award",
                "nomination": nomination.pk,
                f"n{nomination.pk}-citation": "Clear, careful work.",
            },
        )
        self.assertRedirects(response, reverse("showcase:admin"))
        nomination.refresh_from_db()
        self.assertEqual(nomination.status, "awarded")
        award = RecognitionAward.objects.get()
        self.assertEqual(
            (award.user, award.key, award.nomination), (self.w.alice, "clear-communicator", nomination)
        )
        with self.assertRaises(ValidationError):
            services.decline(self.admin, nomination)

    def test_direct_award_and_withdraw(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("showcase:admin"),
            {
                "action": "direct",
                "email": self.w.bob.email,
                "key": "steady-learner",
                "citation": "Kept at it.",
            },
        )
        award = RecognitionAward.objects.get(user=self.w.bob)
        response = self.client.post(
            reverse("showcase:admin"),
            {"action": "direct", "email": "nobody@example.com", "key": "steady-learner", "citation": "X."},
        )
        self.assertContains(response, "active researcher account")
        self.client.post(reverse("showcase:admin"), {"action": "revoke", "award": award.pk})
        award.refresh_from_db()
        self.assertIsNotNone(award.revoked_at)

    def test_researchers_and_owners_cannot_award(self):
        with self.assertRaises(PermissionDenied):
            services.award(self.w.owner, self.w.alice, key="clear-communicator", citation="Self-made.")
        self.client.force_login(self.w.owner)
        response = self.client.post(
            reverse("showcase:admin"),
            {"action": "direct", "email": self.w.alice.email, "key": "clear-communicator", "citation": "x"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(RecognitionAward.objects.exists())

    def test_catalogue_is_not_competitive(self):
        banned = ("severity", "bounty", "reward", "fastest", "top ", "rank", "most ", "leader", "points")
        for item in catalogue.RECOGNITIONS:
            text = f"{item.title} {item.description}".lower()
            for word in banned:
                with self.subTest(key=item.key, word=word):
                    self.assertNotIn(word, text)

    @override_settings(FEEDBACK_ENABLED=True)
    def test_award_appears_in_notifications(self):
        services.award(self.admin, self.w.alice, key="clear-communicator", citation="Clear.")
        self.client.force_login(self.w.alice)
        page = self.client.get(reverse("feedback:notifications")).content.decode()
        self.assertIn("You received the “Clear communicator” recognition", page)
        self.assertIn(reverse("showcase:manage"), page)


class SwitchedOffTests(TestCase):
    def setUp(self):
        self.w = World()
        self.report = move(
            self.w.owner, submitted_report(self.w.alice, self.w.program), "triaging", "accepted"
        )

    def test_nothing_shows_when_off(self):
        self.client.force_login(self.w.owner)
        triage = self.client.get(
            reverse("reports:triage_detail", args=[self.report.reference])
        ).content.decode()
        self.assertNotIn("Nominate for recognition", triage)
        self.client.force_login(self.w.alice)
        self.assertNotIn("Showcase settings", self.client.get(reverse("accounts:profile")).content.decode())
        for name, args in (("showcase:manage", ()), ("showcase:public", ("x",)), ("showcase:admin", ())):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404)

    def test_published_page_is_404_when_switched_off(self):
        profile = ShowcaseProfile.objects.create(
            user=self.w.alice, public_name="Alice", published=True, consented_at="2026-01-01T00:00Z"
        )
        self.assertEqual(Client().get(reverse("showcase:public", args=[profile.token])).status_code, 404)


@override_settings(DEBUG=True)
class SeedDemoRecognitionTests(ShowcaseMixin, TestCase):
    """Phase 3 demo data: additive, through the services, only once, and it
    never creates or publishes a showcase."""

    def run_seed(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("seed_demo", stdout=out)
        return out.getvalue()

    def test_seed_adds_one_award_and_one_nomination_once(self):
        self.assertIn("Recognition: 1 demo award(s) and 1 nomination(s) created.", self.run_seed())
        self.assertIn("Recognition: 0 demo award(s) and 0 nomination(s) created.", self.run_seed())
        self.assertEqual((RecognitionAward.objects.count(), RecognitionNomination.objects.count()), (1, 1))
        self.assertFalse(ShowcaseProfile.objects.exists())

    def test_seed_adds_nothing_when_switched_off(self):
        with override_settings(SHOWCASE_ENABLED=False):
            self.assertIn("so no demo recognition was added", self.run_seed())
        self.assertFalse(RecognitionAward.objects.exists())
