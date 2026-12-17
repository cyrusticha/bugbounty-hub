from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from feedback import notifications, services
from feedback.models import NotificationCursor
from feedback.tests.helpers import FeedbackMixin
from reports import services as report_services
from reports.models import Message
from reports.tests.helpers import World, move, submitted_report


class NotificationTests(FeedbackMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.w = World()
        self.report = submitted_report(self.w.alice, self.w.program, title="Secret invoice title")

    def texts(self, user):
        return [item.text for item in notifications.recent(user)]

    def test_researcher_hears_about_owner_actions_not_their_own(self):
        ref = self.report.reference
        move(self.w.owner, self.report, "triaging")
        report_services.add_message(self.w.owner, self.report, body="Could you add the request?")
        report_services.add_message(self.w.alice, self.report, body="My own reply")
        texts = self.texts(self.w.alice)
        self.assertIn(f"{ref} changed to Triaging", texts)
        self.assertIn(f"New message on {ref}", texts)
        self.assertEqual(texts.count(f"New message on {ref}"), 1)  # not her own reply
        self.assertNotIn(f"{ref} changed to Submitted", texts)  # her own submission

    def test_owner_hears_about_submissions_and_researcher_replies(self):
        ref = self.report.reference
        report_services.add_message(self.w.alice, self.report, body="Extra detail")
        texts = self.texts(self.w.owner)
        self.assertIn(f"New report {ref} submitted", texts)
        self.assertIn(f"New message on {ref}", texts)
        self.assertEqual(self.texts(self.w.other_owner), [])  # another organization hears nothing

    def test_internal_notes_never_notify_the_researcher(self):
        report_services.add_message(
            self.w.owner, self.report, body="Internal only", visibility=Message.Visibility.INTERNAL
        )
        self.assertEqual(self.texts(self.w.alice), [])

    def test_other_researchers_hear_nothing(self):
        move(self.w.owner, self.report, "triaging", "accepted")
        self.assertEqual(self.texts(self.w.bob), [])

    def test_page_shows_reference_and_event_but_never_content(self):
        report_services.add_message(self.w.owner, self.report, body="Please attach the token you used")
        self.client.force_login(self.w.alice)
        page = self.client.get(reverse("feedback:notifications")).content.decode()
        self.assertIn(self.report.reference, page)
        self.assertNotIn("Secret invoice title", page)
        self.assertNotIn("attach the token", page)
        self.assertIn(reverse("reports:detail", args=[self.report.reference]), page)

    def test_owner_links_go_to_triage(self):
        self.client.force_login(self.w.owner)
        page = self.client.get(reverse("feedback:notifications")).content.decode()
        self.assertIn(reverse("reports:triage_detail", args=[self.report.reference]), page)

    def test_unread_count_and_mark_all_read(self):
        move(self.w.owner, self.report, "triaging", "needs_info", reason="Steps please.")
        self.assertEqual(notifications.unread_count(self.w.alice), 2)
        self.client.force_login(self.w.alice)
        page = self.client.get(reverse("dashboards:researcher")).content.decode()
        self.assertIn('2<span class="visually-hidden"> new</span>', page)
        response = self.client.post(reverse("feedback:notifications"))
        self.assertRedirects(response, reverse("feedback:notifications"))
        self.assertTrue(NotificationCursor.objects.filter(user=self.w.alice).exists())
        alice = type(self.w.alice).objects.get(pk=self.w.alice.pk)
        self.assertEqual(notifications.unread_count(alice), 0)
        report_services.add_message(self.w.owner, self.report, body="Thanks")
        alice = type(self.w.alice).objects.get(pk=self.w.alice.pk)
        self.assertEqual(notifications.unread_count(alice), 1)

    def test_rewards_disputes_and_thanks_notify(self):
        ref = self.report.reference
        report = move(self.w.owner, self.report, "triaging", "accepted")
        report_services.record_reward(self.w.owner, report, decision="not_eligible")
        services.send_thanks(self.w.owner, report, body="Great work")
        texts = self.texts(self.w.alice)
        self.assertIn(f"Reward decision recorded on {ref}", texts)
        self.assertIn(f"Thank-you note on {ref}", texts)
        other = move(self.w.owner, submitted_report(self.w.bob, self.w.program), "rejected", reason="No.")
        report_services.open_dispute(self.w.bob, other, reason="Please look again.")
        self.assertIn(f"Dispute opened on {other.reference}", self.texts(self.w.owner))

    def test_navigation_count_costs_at_most_three_queries(self):
        self.client.force_login(self.w.alice)
        url = reverse("reports:mine")

        def count():
            self.client.get(url)
            with CaptureQueriesContext(connection) as queries:
                self.client.get(url)
            return len(queries)

        on = count()
        with override_settings(FEEDBACK_ENABLED=False):
            off = count()
        self.assertLessEqual(on - off, 3)
