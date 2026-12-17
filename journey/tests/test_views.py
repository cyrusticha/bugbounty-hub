"""Pages, the on/off switch (D3), privacy and the panels on existing pages."""

import re

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.tests.helpers import PASSWORD
from journey import services
from journey.models import JourneyProgress
from reports.tests.helpers import World

from .helpers import JourneyMixin, answers

CASE_URL = reverse("journey:case", args=["scope", "alpha"])
JOURNEY_URLS = [
    reverse("journey:home"),
    CASE_URL,
    reverse("journey:milestones"),
    reverse("journey:settings"),
    reverse("journey:reset"),
    reverse("journey:admin_metrics"),
]


class Fixtures:
    @classmethod
    def setUpTestData(cls):
        cls.w = World()
        cls.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )

    def setUp(self):
        super().setUp()
        self.client.force_login(self.w.alice)


class SwitchedOffTests(Fixtures, TestCase):
    """D3: off by default; pages 404 for everyone and no Journey markup anywhere."""

    def test_off_by_default(self):
        from django.conf import settings

        self.assertFalse(settings.JOURNEY_ENABLED)

    def test_every_journey_page_is_404_for_everyone(self):
        clients = {"alice": self.client}
        visitor = self.client_class()
        admin = self.client_class()
        admin.force_login(self.admin)
        clients.update(visitor=visitor, admin=admin)
        for name, client in clients.items():
            for url in JOURNEY_URLS:
                with self.subTest(user=name, url=url):
                    self.assertEqual(client.get(url).status_code, 404)
                    self.assertEqual(client.post(url, {}).status_code, 404)

    def test_no_journey_markup_on_existing_pages(self):
        pages = [
            reverse("dashboards:researcher"),
            reverse("programs:detail", args=[self.w.program.slug]),
            reverse("reports:create", args=[self.w.program.slug]),
            reverse("accounts:profile"),
        ]
        for url in pages:
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertNotIn("/journey/", html)
                self.assertNotIn("journey-", html)

    def test_progress_is_untouched_while_off(self):
        JourneyProgress.objects.create(user=self.w.alice, case_key="scope/alpha", content_version=1)
        self.client.get(reverse("dashboards:researcher"))
        self.assertEqual(JourneyProgress.objects.count(), 1)


class SwitchedOnTests(Fixtures, JourneyMixin, TestCase):
    def test_access_rules(self):
        visitor = self.client_class()
        admin = self.client_class()
        admin.force_login(self.admin)
        for url in JOURNEY_URLS[:-1]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertRedirects(
                    visitor.get(url), f"{reverse('accounts:login')}?next={url}", fetch_redirect_response=False
                )
                self.assertEqual(admin.get(url).status_code, 403)
        metrics = reverse("journey:admin_metrics")
        self.assertEqual(admin.get(metrics).status_code, 200)
        self.assertEqual(self.client.get(metrics).status_code, 403)

    def test_unknown_case_is_404(self):
        self.assertEqual(self.client.get(reverse("journey:case", args=["scope", "nope"])).status_code, 404)

    def test_map_shows_chapters_progress_and_next_case(self):
        response = self.client.get(reverse("journey:home"))
        self.assertContains(response, "Practice Journey")
        self.assertContains(response, "Start: Alpha")
        self.assertContains(response, 'aria-label="0 of 3 cases completed"')
        self.assertContains(response, CASE_URL)

    def test_wrong_then_right_attempt(self):
        alpha = self.case("scope/alpha")
        wrong = {f"q-{k}": v for k, v in answers(alpha, correct=False).items()}
        response = self.client.post(CASE_URL, wrong)
        self.assertContains(response, "0 of 2 right so far")
        self.assertContains(response, "Not quite.")
        self.assertContains(response, 'value="wrong" checked')  # choices are kept on the page, not stored
        right = {f"q-{k}": v for k, v in answers(alpha).items()}
        response = self.client.post(CASE_URL, right)
        self.assertContains(response, "Case complete: Alpha")
        self.assertContains(response, "journey-celebration is-full")
        self.assertContains(response, "Takeaway for Alpha.")
        self.assertContains(response, "Next: Beta")
        # Completed case: shows the field note, with an option to practise again.
        response = self.client.get(CASE_URL)
        self.assertContains(response, "Practise this case again")
        self.assertNotContains(response, "Check my answers")
        self.assertContains(self.client.get(CASE_URL + "?practice=1"), "Check my answers")

    def test_celebration_preference_is_used(self):
        services.set_preferences(self.w.alice, hidden=False, celebration="off")
        alpha = self.case("scope/alpha")
        response = self.client.post(CASE_URL, {f"q-{k}": v for k, v in answers(alpha).items()})
        self.assertContains(response, "journey-celebration is-off")
        self.assertNotContains(response, "journey-stamp-press")

    @override_settings(JOURNEY_CHECK_LIMIT=1)
    def test_flood_returns_429(self):
        self.client.post(CASE_URL, {})
        response = self.client.post(CASE_URL, {})
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Take a breath", status_code=429)

    def test_gallery_pin_and_history(self):
        response = self.client.post(
            reverse("journey:milestones"), {"milestone": "seal-scope", "action": "pin"}
        )
        self.assertRedirects(response, reverse("journey:milestones"))
        self.assertEqual(services.preferences(self.w.alice).pinned, ["seal-scope"])
        response = self.client.get(reverse("journey:milestones"))
        self.assertContains(response, "Pinned · unpin")
        self.assertContains(response, "Scope seal")
        self.assertContains(self.client.get(reverse("dashboards:researcher")), "Scope seal")

    def test_settings_hide_everywhere_and_come_back(self):
        response = self.client.post(reverse("journey:settings"), {"celebration": "reduced", "hidden": "on"})
        self.assertRedirects(response, reverse("accounts:profile"))
        for url in (
            reverse("dashboards:researcher"),
            reverse("programs:detail", args=[self.w.program.slug]),
            reverse("reports:create", args=[self.w.program.slug]),
        ):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertNotIn('href="/journey/"', html)
                self.assertNotIn("journey-card", html)
                self.assertNotIn("journey-glance", html)
                self.assertNotIn("journey-tips", html)
        profile = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile, "Show it again")
        self.client.post(reverse("journey:settings"), {"celebration": "reduced"})
        self.assertContains(self.client.get(reverse("dashboards:researcher")), "journey-card")

    def test_reset_needs_confirmation(self):
        alpha = self.case("scope/alpha")
        services.check_answers(self.w.alice, alpha, answers(alpha))
        response = self.client.post(reverse("journey:reset"), {})
        self.assertContains(response, "Tick the box to confirm.")
        self.assertEqual(JourneyProgress.objects.count(), 1)
        response = self.client.post(reverse("journey:reset"), {"confirm": "on"})
        self.assertRedirects(response, reverse("journey:home"))
        self.assertEqual(JourneyProgress.objects.count(), 0)

    def test_panels_on_existing_pages(self):
        html = self.client.get(reverse("dashboards:researcher")).content.decode()
        self.assertIn("journey-card", html)
        self.assertIn('href="/journey/"', html)
        program = self.client.get(reverse("programs:detail", args=[self.w.program.slug])).content.decode()
        self.assertIn("Scope at a glance", program)
        self.assertIn(CASE_URL, program)
        form = self.client.get(reverse("reports:create", args=[self.w.program.slug])).content.decode()
        self.assertIn("Report craft tips", form)
        # The self-check boxes are outside the report form and have no name, so nothing is submitted.
        self.assertLess(
            form.index("data-journey-tips"),
            form.index('<form method="post" novalidate>', form.index("<main")),
        )
        self.assertNotRegex(form[form.index("data-journey-tips") : form.index("</details>")], r'name="')

    def test_report_submission_unchanged_with_journey_on(self):
        """The marketplace workflow is untouched: drafts still save exactly as before."""
        url = reverse("reports:create", args=[self.w.program.slug])
        response = self.client.post(url, {"title": "Draft with journey on", "action": "draft"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.w.alice.reports.filter(title="Draft with journey on").exists())

    def test_admin_sees_metrics_link_not_journey(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse("dashboards:platform")).content.decode()
        self.assertIn(reverse("journey:admin_metrics"), html)
        self.assertNotIn('href="/journey/"', html)

    def test_no_inline_styles_or_scripts(self):
        """CSP: Journey pages use no style attributes or inline scripts."""
        alpha = self.case("scope/alpha")
        pages = [self.client.get(url) for url in JOURNEY_URLS[:-1]]
        pages.append(self.client.post(CASE_URL, {f"q-{k}": v for k, v in answers(alpha).items()}))
        pages.append(self.client.get(reverse("dashboards:researcher")))
        for response in pages:
            html = response.content.decode()
            self.assertNotRegex(html, r"\sstyle=")
            self.assertEqual(re.findall(r"<script(?![^>]*\ssrc=)[^>]*>", html), [])

    def test_progress_is_private(self):
        """Another researcher, an organisation owner and an administrator never see Alice's progress."""
        alpha = self.case("scope/alpha")
        services.check_answers(self.w.alice, alpha, answers(alpha))
        for user in (self.w.bob, self.w.owner):
            self.client.force_login(user)
            self.assertContains(
                self.client.get(reverse("journey:home")), 'aria-label="0 of 3 cases completed"'
            )
        self.client.force_login(self.admin)
        html = self.client.get(reverse("journey:admin_metrics")).content.decode()
        self.assertNotIn("alice@example.com", html)
        self.assertNotIn("Alice", html)
        # Pilot indicators: shown once, in the page body, never inside <title>.
        self.assertEqual(html.count('id="pilot-heading"'), 1)
        title = html[html.index("<title>") : html.index("</title>")]
        self.assertNotIn("<", title[len("<title>") :])
        self.assertIn("Pilot indicators", html[html.index("<main") :])
