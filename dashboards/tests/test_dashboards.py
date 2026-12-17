"""Metrics (FR-METRIC-01/02) and dashboards (FR-DASH-01 to 04)."""

from datetime import UTC, datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from accounts.tests.helpers import PASSWORD
from dashboards.metrics import median_first_response, response_metrics, waiting_for_response
from dashboards.templatetags.durations import duration
from reports import services
from reports.models import Report
from reports.tests.helpers import World, move, submitted_report

START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class Clock:
    """Patches django.utils.timezone.now, so services and auto_now fields agree."""

    def __init__(self):
        self.now = START
        self.patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)

    def advance(self, **delta):
        self.now += timedelta(**delta)


class DurationFilterTests(SimpleTestCase):
    def test_formats(self):
        self.assertEqual(duration(None), "—")
        self.assertEqual(duration(timedelta(seconds=20)), "under 1 min")
        self.assertEqual(duration(timedelta(minutes=12)), "12 min")
        self.assertEqual(duration(timedelta(hours=5, minutes=10)), "5 h 10 min")
        self.assertEqual(duration(timedelta(days=3, hours=4, minutes=59)), "3 d 4 h")


class MetricTests(TestCase):
    def setUp(self):
        self.w = World()
        self.clock = Clock()
        self.clock.patcher.start()
        self.addCleanup(self.clock.patcher.stop)

    def test_definitions(self):
        # Report A: first response by status change after 2 h, triaged after 5 h, resolved after 1 d.
        a = submitted_report(self.w.alice, self.w.program)
        self.clock.advance(hours=2)
        a = move(self.w.owner, a, "triaging")
        self.clock.advance(hours=3)
        a = move(self.w.owner, a, "accepted")
        self.clock.advance(hours=19)
        a = move(self.w.owner, a, "resolved")
        # Report B: an internal note and a severity change do not count; a public message after 4 h does.
        self.clock.now = START
        b = submitted_report(self.w.bob, self.w.program)
        self.clock.advance(hours=1)
        services.add_message(self.w.owner, b, body="note", visibility="internal")
        services.set_severity(self.w.owner, b, severity="low", reason="x")
        self.clock.advance(hours=3)
        services.add_message(self.w.owner, b, body="Thanks")
        # Report C: still waiting.
        self.clock.now = START + timedelta(hours=10)
        submitted_report(self.w.alice, self.w.program, title="Waiting")
        self.clock.now = START + timedelta(days=2)

        reports = Report.objects.filter(program=self.w.program)
        metrics = response_metrics(reports)
        self.assertEqual(metrics["first_response"].count, 2)
        self.assertEqual(metrics["first_response"].median, timedelta(hours=3))  # median of 2 h and 4 h
        self.assertEqual(metrics["first_response"].average, timedelta(hours=3))
        self.assertEqual((metrics["triage"].count, metrics["triage"].median), (1, timedelta(hours=5)))
        self.assertEqual(metrics["resolution"].median, timedelta(days=1))
        waiting = waiting_for_response(reports)
        self.assertEqual((waiting.count, waiting.oldest), (1, timedelta(hours=38)))
        self.assertEqual(median_first_response(self.w.program), timedelta(hours=3))

    def test_researcher_reply_return_does_not_count(self):
        report = submitted_report(self.w.alice, self.w.program)
        self.clock.advance(hours=1)
        report = move(self.w.owner, report, "needs_info")
        self.clock.advance(hours=5)
        services.add_message(self.w.alice, report, body="More detail")
        report.refresh_from_db()
        self.assertEqual(report.first_response_at - report.submitted_at, timedelta(hours=1))

    def test_empty(self):
        metrics = response_metrics(Report.objects.none())
        self.assertIsNone(metrics["first_response"].median)
        self.assertEqual(waiting_for_response(Report.objects.none()).count, 0)


class DashboardPageTests(TestCase):
    def setUp(self):
        self.w = World()
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.report = submitted_report(self.w.alice, self.w.program)
        self.accepted = move(
            self.w.owner, submitted_report(self.w.alice, self.w.program, title="Two"), "accepted"
        )
        services.record_reward(self.w.owner, self.accepted, decision="awarded", amount_minor=25_000)
        self.needs = move(
            self.w.owner, submitted_report(self.w.bob, self.w.program, title="Three"), "needs_info"
        )
        services.create_draft(self.w.alice, self.w.program, {"title": "My draft"})

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_access(self):
        researcher = reverse("dashboards:researcher")
        platform = reverse("dashboards:platform")
        login = reverse("accounts:login")
        self.assertRedirects(
            Client().get(researcher), f"{login}?next={researcher}", fetch_redirect_response=False
        )
        self.assertRedirects(
            Client().get(platform), f"{login}?next={platform}", fetch_redirect_response=False
        )
        for user in (self.w.alice, self.w.owner):
            self.assertEqual(self.client_for(user).get(platform).status_code, 403)
        admin = self.client_for(self.admin)
        self.assertRedirects(admin.get(researcher), platform, fetch_redirect_response=False)
        self.assertEqual(admin.get(platform).status_code, 200)

    def test_researcher_dashboard(self):
        page = self.client_for(self.w.alice).get(reverse("dashboards:researcher"))
        self.assertContains(page, "My draft")
        self.assertContains(page, "250.00 USD")
        self.assertContains(page, "Accepted: 1")
        self.assertContains(page, "Submitted: 1")
        self.assertContains(page, self.accepted.reference)  # recent activity
        bob = self.client_for(self.w.bob).get(reverse("dashboards:researcher"))
        self.assertContains(bob, "Waiting for you")
        self.assertNotContains(bob, "My draft")
        self.assertNotContains(bob, "250.00 USD")

    def test_organization_dashboard(self):
        page = self.client_for(self.w.owner).get(reverse("organizations:overview"))
        self.assertEqual(page.context["report_total"], 3)
        self.assertEqual(page.context["open_total"], 3)
        self.assertEqual(page.context["waiting"].count, 1)
        self.assertContains(page, "Needs information: 1")
        self.assertContains(page, "High: 1")
        self.assertContains(page, "Time to first response")
        other = self.client_for(self.w.other_owner).get(reverse("organizations:overview"))
        self.assertEqual(other.context["report_total"], 0)  # isolation (FR-ORG-05)

    def test_platform_dashboard(self):
        rejected = move(self.w.owner, self.report, "rejected", reason="No.")
        services.open_dispute(self.w.alice, rejected, reason="Please.")
        page = self.client_for(self.admin).get(reverse("dashboards:platform"))
        self.assertEqual(page.context["report_total"], 3)
        self.assertEqual(page.context["user_count"], 4)  # admins are not counted
        self.assertEqual(page.context["open_dispute_count"], 1)
        self.assertContains(page, rejected.reference)
        self.assertContains(page, "Published: 2")

    def test_program_page_median(self):
        page = self.client.get(reverse("programs:detail", args=[self.w.program.slug]))
        self.assertContains(page, "median time to first response")
        empty = self.client.get(reverse("programs:detail", args=[self.w.other_program.slug]))
        self.assertContains(empty, "no responses yet")

    def test_navigation(self):
        self.assertContains(self.client_for(self.w.alice).get("/"), reverse("dashboards:researcher"))
        admin_home = self.client_for(self.admin).get("/")
        self.assertContains(admin_home, reverse("dashboards:platform"))
        self.assertContains(admin_home, reverse("reports:admin_disputes"))
        self.assertNotContains(admin_home, reverse("dashboards:researcher"))
