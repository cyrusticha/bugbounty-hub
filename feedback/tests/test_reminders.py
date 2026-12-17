"""Phase 3 optional practice reminders (F25): off by default, in-app only,
at most one at a time, generic wording, no streaks or penalties."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from feedback import notifications, reminders
from feedback.models import ReminderPreference
from feedback.tests.helpers import FeedbackMixin
from journey import services as journey
from journey.content import get_content
from journey.models import JourneyProgress
from reports.tests.helpers import World


def fresh(user):
    """The same user without this request's cached reads."""
    for name in ("_feedback_last_read", "_feedback_reminder", "_journey_preference"):
        if hasattr(user, name):
            delattr(user, name)
    return user


class ReminderTests(FeedbackMixin, TestCase):
    journey = True

    def setUp(self):
        super().setUp()
        self.w = World()
        self.alice = self.w.alice

    def switch_on(self, days=7, started_days_ago=0):
        reminders.set_preference(self.alice, enabled=True, interval_days=days)
        ReminderPreference.objects.filter(user=self.alice).update(
            starts_at=timezone.now() - timedelta(days=started_days_ago)
        )
        return fresh(self.alice)

    def test_off_by_default(self):
        self.assertIsNone(reminders.preference(self.alice))
        self.assertIsNone(reminders.due_at(self.alice, now=timezone.now() + timedelta(days=400)))
        self.client.force_login(self.alice)
        page = self.client.get(reverse("feedback:reminders")).content.decode()
        self.assertNotIn('name="enabled" checked', page)
        self.assertNotIn(reminders.TEXT, self.client.get(reverse("feedback:notifications")).content.decode())

    def test_not_due_within_the_interval(self):
        self.switch_on(days=7, started_days_ago=6)
        self.assertIsNone(reminders.due_at(self.alice))

    def test_one_reminder_at_most(self):
        self.switch_on(days=7, started_days_ago=40)
        items = [item for item in notifications.recent(fresh(self.alice)) if item.text == reminders.TEXT]
        self.assertEqual(len(items), 1)
        self.assertEqual(notifications.unread_count(fresh(self.alice)), 1)

    def test_practice_within_the_interval_means_no_reminder(self):
        self.switch_on(days=7, started_days_ago=30)
        self.assertIsNotNone(reminders.due_at(fresh(self.alice)))
        case = get_content().published_cases()[0]
        journey.complete_case_version(self.alice, case)
        self.assertIsNone(reminders.due_at(fresh(self.alice)))

    def test_no_reminder_about_time_before_switching_on(self):
        JourneyProgress.objects.create(
            user=self.alice,
            case_key="scope/x",
            content_version=1,
            started_at=timezone.now() - timedelta(days=90),
        )
        reminders.set_preference(self.alice, enabled=True, interval_days=7)
        self.assertIsNone(reminders.due_at(fresh(self.alice)))

    def test_wording_is_generic(self):
        self.switch_on(days=7, started_days_ago=10)
        item = reminders.notification(fresh(self.alice), since=timezone.now() - timedelta(days=60))
        self.assertEqual(item.text, reminders.TEXT)
        for word in ("streak", "missed", "lost", "%", "completed", "of "):
            self.assertNotIn(word, item.text.lower())
        self.assertEqual(item.url, reverse("journey:home"))

    def test_switching_off_stops_reminders_at_once(self):
        self.switch_on(days=7, started_days_ago=10)
        reminders.set_preference(self.alice, enabled=False, interval_days=7)
        self.assertIsNone(reminders.due_at(fresh(self.alice)))

    def test_hidden_journey_means_no_reminder(self):
        self.switch_on(days=7, started_days_ago=10)
        journey.set_preferences(self.alice, hidden=True, celebration="full")
        self.assertIsNone(reminders.due_at(fresh(self.alice)))
        with self.assertRaises(PermissionDenied):
            reminders.set_preference(fresh(self.alice), enabled=True, interval_days=7)

    def test_settings_page(self):
        self.client.force_login(self.alice)
        response = self.client.post(reverse("feedback:reminders"), {"enabled": "on", "interval_days": "14"})
        self.assertRedirects(response, reverse("feedback:reminders"))
        pref = ReminderPreference.objects.get(user=self.alice)
        self.assertEqual((pref.enabled, pref.interval_days), (True, 14))
        response = self.client.post(reverse("feedback:reminders"), {"interval_days": "3"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ReminderPreference.objects.get(user=self.alice).enabled)

    def test_administrators_cannot_use_reminders(self):
        from django.contrib.auth import get_user_model

        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password="x-Strong-Pass-123", display_name="Root"
        )
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("feedback:reminders")).status_code, 403)


class ReminderWithoutJourneyTests(FeedbackMixin, TestCase):
    journey = False

    def test_needs_the_journey(self):
        alice = World().alice
        self.client.force_login(alice)
        self.assertContains(self.client.get(reverse("feedback:reminders")), "need the Practice Journey")
        response = self.client.post(reverse("feedback:reminders"), {"enabled": "on", "interval_days": "7"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ReminderPreference.objects.exists())


@override_settings(FEEDBACK_ENABLED=False)
class ReminderSwitchedOffTests(TestCase):
    def test_404_when_feedback_is_off(self):
        self.client.force_login(World().alice)
        self.assertEqual(self.client.get(reverse("feedback:reminders")).status_code, 404)
