"""Remaining items from the plan's testing list (section 5): hiding, privacy of
answer keys, query budget, suspended users, URL design, accessibility hooks,
spaced retries, duplicate keys and the marketplace with the Journey on."""

import re
import shutil
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import get_resolver, reverse

from accounts.tests.helpers import make_user
from core.tests_permission_matrix import OFF, USERS, MatrixFixtures
from journey import services
from journey.content import ContentError, load_content
from journey.throttle import allow_check

from .helpers import JourneyMixin, answers, copy_fixture, edit_json

CASE_URL = reverse("journey:case", args=["scope", "alpha"])


class HiddenTests(JourneyMixin, TestCase):
    """Hidden: 404 on Journey pages, except settings and reset (the way back)."""

    def setUp(self):
        super().setUp()
        self.alice = make_user()
        self.client.force_login(self.alice)
        services.set_preferences(self.alice, hidden=True, celebration="full")

    def test_pages_404_but_settings_and_reset_stay(self):
        for url in (reverse("journey:home"), CASE_URL, reverse("journey:milestones")):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url, {}).status_code, 404)
        settings_page = self.client.get(reverse("journey:settings"))
        self.assertEqual(settings_page.status_code, 200)
        self.assertNotContains(settings_page, 'href="/journey/"')  # no link into hidden pages
        self.assertEqual(self.client.get(reverse("journey:reset")).status_code, 200)
        response = self.client.post(reverse("journey:reset"), {"confirm": "on"})
        self.assertRedirects(response, reverse("journey:settings"))


class AnswerKeyTests(JourneyMixin, TestCase):
    """No answer key or unchosen explanation reaches the browser before it is earned."""

    def setUp(self):
        super().setUp()
        self.client.force_login(make_user())

    def test_unanswered_case_reveals_nothing(self):
        html = self.client.get(CASE_URL).content.decode()
        self.assertNotIn("Explanation for", html)
        self.assertNotIn(
            "correct", re.sub(r"is-correct|journey-question", "", html).lower().replace("incorrect", "")
        )
        self.assertNotIn("Takeaway for Alpha", html)

    def test_attempt_reveals_only_chosen_explanations(self):
        html = self.client.post(CASE_URL, {"q-q1": "wrong"}).content.decode()
        self.assertIn("Explanation for Wrong answer.", html)
        self.assertNotIn("Explanation for Right answer.", html)
        self.assertNotIn("Takeaway for Alpha", html)


class QueryBudgetTests(JourneyMixin, TestCase):
    def test_dashboard_card_adds_at_most_two_queries(self):
        user = make_user()
        alpha = self.case("scope/alpha")
        services.check_answers(user, alpha, answers(alpha))
        services.pin(user, "seal-scope")
        self.client.force_login(user)
        url = reverse("dashboards:researcher")

        def count():
            self.client.get(url)  # warm caches (sessions, content files)
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get(url).status_code, 200)
            return len(queries)

        with_journey = count()
        with override_settings(JOURNEY_ENABLED=False):
            without = count()
        self.assertLessEqual(with_journey - without, 2)


class AccountStateTests(JourneyMixin, TestCase):
    def test_suspended_researcher_is_signed_out(self):
        alice = make_user()
        self.client.force_login(alice)
        alice.is_active = False
        alice.suspended_reason = "Testing."
        alice.save()
        response = self.client.get(reverse("journey:home"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_no_journey_url_takes_a_record_identifier(self):
        """IDOR by design: progress is always the signed-in user's own; no URL names a user or row."""
        for pattern in get_resolver().url_patterns:
            if getattr(pattern, "namespace", None) == "journey":
                for sub in pattern.url_patterns:
                    self.assertNotRegex(str(sub.pattern), r"<int:|<pk|user")


class AccessibilityTests(JourneyMixin, TestCase):
    def test_status_regions_and_labels(self):
        self.client.force_login(make_user())
        alpha = self.case("scope/alpha")
        html = self.client.post(CASE_URL, {f"q-{k}": v for k, v in answers(alpha).items()}).content.decode()
        self.assertIn('class="journey-celebration is-full" role="status"', html)
        partial = self.client.post(reverse("journey:case", args=["scope", "beta"]), {}).content.decode()
        self.assertRegex(partial, r'role="status" tabindex="-1" data-journey-result')
        self.assertIn("<legend", partial)  # each question is a labelled group of radio buttons
        home = self.client.get(reverse("journey:home")).content.decode()
        self.assertIn('role="img" aria-label="1 of 3 cases completed"', home)
        self.assertIn('<ol class="journey-trail" aria-label="Chapters">', home)  # the map is a text list

    def test_reduced_motion_rules_exist(self):
        css = (Path(settings.BASE_DIR) / "static" / "css" / "app.css").read_text(encoding="utf-8")
        journey_css = css[css.index("13. Practice Journey ---") :]
        self.assertIn("@media (prefers-reduced-motion: reduce)", journey_css)
        self.assertIn(".journey-celebration .journey-stamp-press { animation: none", journey_css)


class RetryTests(JourneyMixin, TestCase):
    def test_two_hundred_spaced_checks_never_block(self):
        alice = make_user()
        start = 2_000_000.0
        for i in range(200):
            self.assertTrue(allow_check(alice, start + i * 2))  # one check every two seconds


class DuplicateKeyTests(TestCase):
    def setUp(self):
        self.root = copy_fixture()
        self.addCleanup(shutil.rmtree, self.root, True)

    def problems(self):
        with self.assertRaises(ContentError) as caught:
            load_content(self.root)
        return caught.exception.problems

    def test_duplicate_question_and_option_ids(self):
        def dup(d):
            d["questions"][1]["id"] = "q1"
            d["questions"][0]["options"][1]["id"] = "right"

        edit_json(self.root / "cases" / "scope" / "alpha.json", dup)
        problems = self.problems()
        self.assertTrue(any("question id 'q1' is used twice" in p for p in problems), problems)
        self.assertTrue(any("option id 'right' is used twice" in p for p in problems), problems)

    def test_duplicate_milestone_and_chapter_keys(self):
        edit_json(self.root / "milestones.json", lambda d: d["milestones"].append(dict(d["milestones"][0])))
        edit_json(self.root / "chapters.json", lambda d: d["chapters"].append(dict(d["chapters"][0])))
        problems = self.problems()
        self.assertTrue(any("milestone stamp-alpha: key used twice" in p for p in problems), problems)
        self.assertTrue(any("chapter scope: key used twice" in p for p in problems), problems)


@override_settings(JOURNEY_ENABLED=True)
class MarketplaceWithJourneyOnTests(MatrixFixtures, TestCase):
    """Every marketplace page answers exactly as before with the Journey switched on."""

    def test_permission_matrix_unchanged(self):
        clients = self.clients()
        for name, (args, expected) in self.matrix().items():
            if expected == OFF:
                continue
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, expected, strict=True):
                with self.subTest(url=name, user=user):
                    self.check(clients[user].get(url), outcome, url)

    def test_reporting_and_triage_flow(self):
        from reports import services as report_services
        from reports.tests.helpers import submitted_report

        report = submitted_report(self.w.bob, self.w.program, title="Journey on")
        report = report_services.change_status(
            self.w.owner, report, new_status="triaging", expected_status=report.status, reason=""
        )
        self.assertEqual(report.status, "triaging")
