import re

from django.test import TestCase, override_settings
from django.urls import reverse

from core.tests_permission_matrix import OFF, OWNER_LIST, OWNER_PAGE, USERS, MatrixFixtures
from feedback import services
from feedback.outcomes import EXPLANATIONS, PRACTICE_FOR, SEVERITY_PRACTICE, STARTERS
from feedback.tests.helpers import FeedbackMixin
from journey import services as journey
from journey.content import get_content
from reports.models import ReportStatus
from reports.tests.helpers import World, move, submitted_report

MEMBERS = ("login", 200, 200, 200, 200, 403)


class SwitchedOnMatrixTests(FeedbackMixin, MatrixFixtures, TestCase):
    """With the feedback features on, every marketplace page answers exactly
    as before, and the new pages follow their own rules."""

    def test_permission_matrix(self):
        template = services.create_template(self.w.owner, self.w.org, status="rejected", title="T", body="B")
        ref = self.report.reference
        expected = dict(self.matrix())
        expected.update(
            {
                "feedback:notifications": ((), MEMBERS),
                "feedback:outcomes": ((), MEMBERS),
                "feedback:templates": ((), OWNER_LIST),
                "feedback:template_create": ((), OWNER_LIST),
                "feedback:template_edit": ((template.pk,), OWNER_PAGE),
                "feedback:template_delete": ((template.pk,), OWNER_PAGE),
                "feedback:thanks": ((ref,), OWNER_PAGE),
            }
        )
        clients = self.clients()
        for name, (args, codes) in expected.items():
            if codes == OFF:
                continue
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, codes, strict=True):
                with self.subTest(url=name, user=user):
                    self.check(clients[user].get(url), outcome, url)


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
        for marker in ("data-coaching-target", "Thank-you note", "Coaching templates", "nav-notifications"):
            self.assertNotIn(marker, triage)
        self.client.force_login(self.w.alice)
        for name in ("reports:mine", "dashboards:researcher"):
            page = self.client.get(reverse(name)).content.decode()
            self.assertNotIn("nav-notifications", page)
            self.assertNotIn("outcomes", page.lower().replace("outcomes_", ""))
        detail = self.client.get(reverse("reports:detail", args=[self.report.reference])).content.decode()
        self.assertNotIn("About this outcome", detail)


class OutcomesTests(FeedbackMixin, TestCase):
    journey = True

    def setUp(self):
        super().setUp()
        self.w = World()

    def test_lists_only_own_reviewed_reports_with_reason_and_no_totals(self):
        mine = move(
            self.w.owner,
            submitted_report(self.w.alice, self.w.program, title="Mine"),
            "not_reproducible",
            reason="We followed step 3 and saw a 404.",
        )
        submitted_report(self.w.alice, self.w.program, title="Still waiting")
        move(
            self.w.owner,
            submitted_report(self.w.bob, self.w.program, title="Bob's report"),
            "rejected",
            reason="No.",
        )
        self.client.force_login(self.w.alice)
        page = self.client.get(reverse("feedback:outcomes")).content.decode()
        self.assertIn(mine.reference, page)
        self.assertIn("We followed step 3", page)
        self.assertIn(EXPLANATIONS[ReportStatus.NOT_REPRODUCIBLE][:30], page)
        self.assertNotIn("Still waiting", page)
        self.assertNotIn("Bob&#x27;s report", page)
        main = page[page.index("<main") :]
        self.assertIsNone(re.search(r"\d+\s*%", main), "no rates")
        for word in ("total", "score", "rank", "average"):
            self.assertNotIn(f"your {word}", main.lower())
        practice = get_content().case(PRACTICE_FOR[ReportStatus.NOT_REPRODUCIBLE])
        self.assertIn(practice.title, page)

    def test_no_practice_links_when_journey_hidden_or_off(self):
        move(
            self.w.owner, submitted_report(self.w.alice, self.w.program), "out_of_scope", reason="Not listed."
        )
        practice = get_content().case(PRACTICE_FOR[ReportStatus.OUT_OF_SCOPE])
        self.client.force_login(self.w.alice)
        self.assertContains(self.client.get(reverse("feedback:outcomes")), practice.title)
        journey.set_preferences(self.w.alice, hidden=True, celebration="full")
        self.assertNotContains(self.client.get(reverse("feedback:outcomes")), practice.title)
        journey.set_preferences(self.w.alice, hidden=False, celebration="full")
        with override_settings(JOURNEY_ENABLED=False):
            self.assertNotContains(self.client.get(reverse("feedback:outcomes")), practice.title)

    def test_severity_difference_links_to_calibration(self):
        report = move(
            self.w.owner,
            submitted_report(self.w.alice, self.w.program, suggested_severity="critical"),
            "triaging",
            "accepted",
        )
        self.client.force_login(self.w.alice)
        page = self.client.get(reverse("reports:detail", args=[report.reference])).content.decode()
        self.assertIn("About this outcome", page)
        self.assertIn(get_content().case(SEVERITY_PRACTICE).title, page)

    def test_mapped_practice_cases_and_starters_exist(self):
        content = get_content()
        for key in [*PRACTICE_FOR.values(), SEVERITY_PRACTICE]:
            with self.subTest(case=key):
                self.assertIsNotNone(content.case(key))
        coaching = {status.value for status in ReportStatus} - {"draft"}
        for _key, status, _title, body in STARTERS:
            self.assertIn(status, coaching)
            self.assertLessEqual(len(body), 2000)


class NextPracticeStepTests(FeedbackMixin, TestCase):
    journey = True

    def test_dashboard_suggests_practice_matching_latest_outcome(self):
        w = World()
        report = move(
            w.owner, submitted_report(w.alice, w.program), "triaging", "needs_info", reason="Steps please."
        )
        self.client.force_login(w.alice)
        page = self.client.get(reverse("dashboards:researcher")).content.decode()
        case = get_content().case(PRACTICE_FOR[ReportStatus.NEEDS_INFO])
        self.assertIn("Suggested next practice", page)
        self.assertIn(case.title, page)
        self.assertIn(report.reference, page)
        # A report that has moved on (the researcher replied) no longer drives a suggestion.
        from reports import services as report_services

        report_services.add_message(w.alice, report, body="Here are the steps.")
        report.refresh_from_db()
        self.assertEqual(report.status, "triaging")
        page = self.client.get(reverse("dashboards:researcher")).content.decode()
        self.assertNotIn("Suggested next practice", page)
        report = move(w.owner, report, "needs_info", reason="One more detail.")
        # Once that case is completed, the suggestion falls back to the normal order.
        journey.complete_case_version(w.alice, case)
        page = self.client.get(reverse("dashboards:researcher")).content.decode()
        self.assertNotIn("Suggested next practice", page)


class AccessibilityTests(FeedbackMixin, TestCase):
    def test_new_pages_have_one_h1_and_labelled_controls(self):
        w = World()
        report = move(w.owner, submitted_report(w.alice, w.program), "triaging", "accepted")
        services.create_template(w.owner, w.org, status="rejected", title="T", body="B")
        pages = [
            (w.alice, reverse("feedback:notifications")),
            (w.alice, reverse("feedback:outcomes")),
            (w.owner, reverse("feedback:templates")),
            (w.owner, reverse("feedback:template_create")),
            (w.owner, reverse("feedback:thanks", args=[report.reference])),
            (w.owner, reverse("reports:triage_detail", args=[report.reference])),
        ]
        for user, url in pages:
            with self.subTest(url=url):
                self.client.force_login(user)
                page = self.client.get(url).content.decode()
                self.assertEqual(page.count("<h1"), 1)
                for control in re.findall(r'<(?:select|textarea)[^>]*id="([^"]+)"', page):
                    self.assertIn(f'for="{control}"', page)
                self.assertNotIn("style=", page[page.index("<main") :])
                self.assertNotIn("onclick", page)
