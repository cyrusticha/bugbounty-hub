from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from feedback import services
from feedback.models import ReasonTemplate, ThankYouNote
from feedback.tests.helpers import FeedbackMixin
from reports.tests.helpers import World, move, submitted_report


class TemplateTests(FeedbackMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.w = World()

    def make(self, **kwargs):
        data = {"status": "needs_info", "title": "Steps", "body": "Please add steps."} | kwargs
        return services.create_template(self.w.owner, self.w.org, **data)

    def test_create_edit_delete_are_audited(self):
        template = self.make()
        services.update_template(
            self.w.owner, template, status="out_of_scope", title="Scope", body="Not listed."
        )
        services.delete_template(self.w.owner, template)
        actions = list(
            AuditLog.objects.filter(action__startswith="feedback.template").values_list("action", flat=True)
        )
        self.assertEqual(
            sorted(actions),
            sorted([services.TEMPLATE_CREATED, services.TEMPLATE_CHANGED, services.TEMPLATE_DELETED]),
        )
        self.assertFalse(ReasonTemplate.objects.exists())

    def test_validation(self):
        self.make()
        for kwargs in (
            {"title": "steps"},
            {"status": "accepted", "title": "x"},
            {"body": "  ", "title": "y"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                self.make(**kwargs)

    def test_database_rejects_bad_rows(self):
        for kwargs in ({"status": "accepted"}, {"title": ""}, {"body": ""}):
            with self.subTest(kwargs=kwargs), self.assertRaises(IntegrityError), transaction.atomic():
                data = {
                    "organization": self.w.org,
                    "status": "needs_info",
                    "title": "T",
                    "body": "B",
                } | kwargs
                ReasonTemplate.objects.create(**data)

    def test_limit_per_organization(self):
        ReasonTemplate.objects.bulk_create(
            ReasonTemplate(organization=self.w.org, status="rejected", title=f"T{n}", body="B")
            for n in range(ReasonTemplate.MAX_PER_ORGANIZATION)
        )
        with self.assertRaises(ValidationError):
            self.make()

    def test_owner_pages_and_isolation(self):
        template = self.make()
        self.client.force_login(self.w.owner)
        response = self.client.post(
            reverse("feedback:template_create"),
            {"status": "rejected", "title": "Intended", "body": "By design."},
        )
        self.assertRedirects(response, reverse("feedback:templates"))
        page = self.client.get(reverse("feedback:templates")).content.decode()
        self.assertIn("Intended", page)
        self.assertIn("Platform starters", page)
        prefilled = self.client.get(reverse("feedback:template_create") + "?starter=not-reproducible")
        self.assertContains(prefilled, "Couldn&#x27;t reproduce")
        self.client.force_login(self.w.other_owner)
        self.assertEqual(
            self.client.get(reverse("feedback:template_edit", args=[template.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.post(reverse("feedback:template_delete", args=[template.pk])).status_code, 404
        )
        self.assertNotIn("Steps", self.client.get(reverse("feedback:templates")).content.decode())

    def test_delete_needs_confirmation(self):
        template = self.make()
        self.client.force_login(self.w.owner)
        url = reverse("feedback:template_delete", args=[template.pk])
        self.assertEqual(self.client.post(url, {}).status_code, 200)
        self.assertTrue(ReasonTemplate.objects.filter(pk=template.pk).exists())
        self.assertRedirects(self.client.post(url, {"confirm": "on"}), reverse("feedback:templates"))
        self.assertFalse(ReasonTemplate.objects.filter(pk=template.pk).exists())

    def test_triage_picker_offers_own_templates_and_starters(self):
        self.make(title="Our steps template")
        report = submitted_report(self.w.alice, self.w.program)
        self.client.force_login(self.w.owner)
        page = self.client.get(reverse("reports:triage_detail", args=[report.reference])).content.decode()
        self.assertIn('data-coaching-target="status_reason"', page)
        self.assertIn("Our steps template", page)
        self.assertIn("Couldn&#x27;t reproduce", page)
        # The picker has no name, so it is never submitted; status rules are unchanged.
        self.assertNotIn('name="coaching', page)
        response = self.client.post(
            reverse("reports:triage_detail", args=[report.reference]),
            {"form": "status", "new_status": "rejected", "reason": "", "expected_status": report.status},
        )
        self.assertEqual(response.status_code, 200)  # a reason is still required
        report.refresh_from_db()
        self.assertEqual(report.status, "submitted")


class ThanksTests(FeedbackMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.w = World()
        self.report = submitted_report(self.w.alice, self.w.program)

    def test_only_on_accepted_or_resolved_and_only_once(self):
        with self.assertRaises(ValidationError):
            services.send_thanks(self.w.owner, self.report, body="Thanks")
        report = move(self.w.owner, self.report, "triaging", "accepted")
        services.send_thanks(self.w.owner, report, body="Thanks for the clear steps")
        with self.assertRaises(ValidationError):
            services.send_thanks(self.w.owner, report, body="Again")
        self.assertEqual(ThankYouNote.objects.count(), 1)
        self.assertTrue(AuditLog.objects.filter(action=services.THANKS_SENT).exists())

    def test_other_organizations_cannot_thank(self):
        report = move(self.w.owner, self.report, "triaging", "accepted")
        with self.assertRaises(PermissionDenied):
            services.send_thanks(self.w.other_owner, report, body="Hi")
        self.client.force_login(self.w.other_owner)
        url = reverse("feedback:thanks", args=[report.reference])
        self.assertEqual(self.client.post(url, {"body": "Hi"}).status_code, 404)

    def test_flow_through_pages(self):
        report = move(self.w.owner, self.report, "triaging", "accepted")
        self.client.force_login(self.w.owner)
        triage = self.client.get(reverse("reports:triage_detail", args=[report.reference]))
        self.assertContains(triage, "Write a thank-you note")
        response = self.client.post(
            reverse("feedback:thanks", args=[report.reference]), {"body": "Lovely report"}
        )
        self.assertRedirects(response, reverse("reports:triage_detail", args=[report.reference]))
        self.client.force_login(self.w.alice)
        detail = self.client.get(reverse("reports:detail", args=[report.reference]))
        self.assertContains(detail, "Lovely report")
        self.assertContains(detail, "Private to you")

    def test_never_totalled(self):
        report = move(self.w.owner, self.report, "triaging", "accepted")
        services.send_thanks(self.w.owner, report, body="Lovely report")
        self.client.force_login(self.w.alice)
        for name in ("dashboards:researcher", "feedback:outcomes", "accounts:profile"):
            with self.subTest(page=name):
                page = self.client.get(reverse(name)).content.decode().lower()
                self.assertNotIn("thank-you notes:", page)
                self.assertNotIn("notes received", page)


@override_settings(DEBUG=True)
class SeedDemoFeedbackTests(FeedbackMixin, TestCase):
    """D8 demo data: additive, through the services, and only once."""

    def run_seed(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("seed_demo", stdout=out)
        return out.getvalue()

    def test_seed_adds_templates_and_one_note_once(self):
        text = self.run_seed()
        self.assertRegex(
            text, r"Feedback: \d+ demo coaching template\(s\) and 1 thank-you note\(s\) created\."
        )
        self.assertGreater(ReasonTemplate.objects.count(), 0)
        before = (ReasonTemplate.objects.count(), ThankYouNote.objects.count())
        self.assertIn(
            "Feedback: 0 demo coaching template(s) and 0 thank-you note(s) created.", self.run_seed()
        )
        self.assertEqual((ReasonTemplate.objects.count(), ThankYouNote.objects.count()), before)

    def test_seed_adds_nothing_when_switched_off(self):
        with override_settings(FEEDBACK_ENABLED=False):
            self.assertIn("Feedback features are switched off", self.run_seed())
        self.assertFalse(ReasonTemplate.objects.exists())
