"""Report pages: permission matrix (section 2.8), full workflow over HTTP,
privacy of internal notes and emails, escaping of evidence."""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.tests.helpers import PASSWORD
from programs import services as program_services
from reports import services
from reports.models import Message, Report

from .helpers import World, move, report_data, submitted_report

LOGIN = reverse("accounts:login")


def form_data(program, **overrides):
    data = report_data(program, **overrides)
    data["asset"] = data["asset"].pk if data["asset"] else ""
    data["category"] = data["category"].pk if data["category"] else ""
    return data


class Base(TestCase):
    def setUp(self):
        self.w = World()
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.report = submitted_report(self.w.alice, self.w.program)
        self.draft = services.create_draft(self.w.alice, self.w.program, {"title": "Alice draft"})

    def as_user(self, user):
        client = Client()
        if user is not None:
            client.force_login(user)
        return client


class PermissionMatrixTests(Base):
    def test_matrix(self):
        ref = self.report.reference
        urls = {
            "mine": reverse("reports:mine"),
            "detail": reverse("reports:detail", args=[ref]),
            "edit_draft": reverse("reports:edit_draft", args=[self.draft.pk]),
            "delete_draft": reverse("reports:delete_draft", args=[self.draft.pk]),
            "create": reverse("reports:create", args=[self.w.program.slug]),
            "triage": reverse("reports:triage"),
            "triage_detail": reverse("reports:triage_detail", args=[ref]),
        }
        expected = {
            # visitor, alice (author), bob (other researcher), owner A, owner B, admin
            "mine": ("login", 200, 200, 200, 200, 200),
            "detail": ("login", 200, 404, 404, 404, 404),
            "edit_draft": ("login", 200, 404, 404, 404, 404),
            "delete_draft": ("login", 200, 404, 404, 404, 404),
            "create": ("login", 200, 200, 403, 200, 403),
            "triage": ("login", "org", "org", 200, 200, 403),
            "triage_detail": ("login", "org", "org", 200, 404, 403),
        }
        users = (None, self.w.alice, self.w.bob, self.w.owner, self.w.other_owner, self.admin)
        for name, url in urls.items():
            for user, outcome in zip(users, expected[name], strict=True):
                with self.subTest(url=name, user=user):
                    response = self.as_user(user).get(url)
                    if outcome == "login":
                        self.assertRedirects(response, f"{LOGIN}?next={url}", fetch_redirect_response=False)
                    elif outcome == "org":
                        self.assertRedirects(
                            response, reverse("organizations:create"), fetch_redirect_response=False
                        )
                    else:
                        self.assertEqual(response.status_code, outcome)

    def test_wrong_user_posts_change_nothing(self):
        ref = self.report.reference
        bob = self.as_user(self.w.bob)
        bob.post(reverse("reports:detail", args=[ref]), {"body": "intrusion"})
        bob.post(reverse("reports:edit_draft", args=[self.draft.pk]), {"title": "hijack", "action": "draft"})
        bob.post(reverse("reports:delete_draft", args=[self.draft.pk]))
        other = self.as_user(self.w.other_owner)
        other.post(reverse("reports:triage_detail", args=[ref]), {"form": "status", "new_status": "rejected"})
        alice = self.as_user(self.w.alice)
        response = alice.post(
            reverse("reports:triage_detail", args=[ref]), {"form": "status", "new_status": "accepted"}
        )
        self.assertRedirects(response, reverse("organizations:create"), fetch_redirect_response=False)
        self.draft.refresh_from_db()
        self.report.refresh_from_db()
        self.assertEqual((self.draft.title, self.report.status), ("Alice draft", "submitted"))
        self.assertFalse(Message.objects.exists())

    def test_drafts_never_reach_triage(self):
        response = self.as_user(self.w.owner).get(reverse("reports:triage"))
        self.assertContains(response, self.report.reference)
        self.assertNotContains(response, "Alice draft")
        self.assertEqual(response.context["page"].paginator.count, 1)


class ResearcherFlowTests(Base):
    def setUp(self):
        super().setUp()
        self.client = self.as_user(self.w.bob)
        self.create_url = reverse("reports:create", args=[self.w.program.slug])

    def test_program_page_offers_submit(self):
        page = self.client.get(reverse("programs:detail", args=[self.w.program.slug]))
        self.assertContains(page, self.create_url)
        own = self.as_user(self.w.owner).get(reverse("programs:detail", args=[self.w.program.slug]))
        self.assertContains(own, "own organization")
        visitor = Client().get(reverse("programs:detail", args=[self.w.program.slug]))
        self.assertContains(visitor, "Sign in to submit a report")

    def test_save_draft_then_submit(self):
        response = self.client.post(self.create_url, {"title": "Half done", "action": "draft"}, follow=True)
        self.assertContains(response, "Draft saved")
        draft = Report.objects.get(researcher=self.w.bob, title="Half done")
        edit = reverse("reports:edit_draft", args=[draft.pk])
        refused = self.client.post(edit, {**form_data(self.w.program), "action": "submit"})
        self.assertContains(refused, "Confirm that you followed the program rules.")
        draft.refresh_from_db()
        self.assertTrue(draft.is_draft)
        self.assertEqual(draft.title, "IDOR on invoices")  # the draft was still saved
        done = self.client.post(
            edit, {**form_data(self.w.program), "declaration": "on", "action": "submit"}, follow=True
        )
        draft.refresh_from_db()
        self.assertContains(done, f"Report submitted as {draft.reference}.")
        self.assertEqual(self.client.get(edit).status_code, 404)  # no longer a draft

    def test_submit_directly_and_forged_fields_ignored(self):
        data = {
            **form_data(self.w.program),
            "declaration": "on",
            "action": "submit",
            "status": "accepted",
            "final_severity": "critical",
            "reference": "BB-1999-99999",
            "researcher": self.w.alice.pk,
        }
        self.client.post(self.create_url, data)
        report = Report.objects.get(researcher=self.w.bob)
        self.assertEqual((report.status, report.final_severity), ("submitted", None))
        self.assertNotEqual(report.reference, "BB-1999-99999")

    def test_out_of_program_asset_refused_by_form(self):
        foreign = self.w.other_program.assets.get()
        response = self.client.post(
            self.create_url, {**form_data(self.w.program), "asset": foreign.pk, "action": "draft"}
        )
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(Report.objects.filter(researcher=self.w.bob).exists())

    def test_refused_page_for_paused_program(self):
        program_services.change_status(
            self.w.owner, self.w.program, new_status="paused", expected_status="published"
        )
        response = self.client.get(self.create_url)
        self.assertContains(response, "not accepting reports", status_code=403)

    def test_delete_draft(self):
        alice = self.as_user(self.w.alice)
        url = reverse("reports:delete_draft", args=[self.draft.pk])
        self.assertContains(alice.get(url), "Delete this draft?")
        alice.post(url)
        self.assertFalse(Report.objects.filter(pk=self.draft.pk).exists())

    def test_my_reports_filter(self):
        alice = self.as_user(self.w.alice)
        everything = alice.get(reverse("reports:mine"))
        self.assertContains(everything, self.report.reference)
        self.assertContains(everything, "Alice draft")
        drafts = alice.get(reverse("reports:mine"), {"status": "draft"})
        self.assertNotContains(drafts, self.report.reference)


class TriageFlowTests(Base):
    def setUp(self):
        super().setUp()
        self.owner = self.as_user(self.w.owner)
        self.alice = self.as_user(self.w.alice)
        self.url = reverse("reports:triage_detail", args=[self.report.reference])
        self.researcher_url = reverse("reports:detail", args=[self.report.reference])

    def post(self, **data):
        self.report.refresh_from_db()
        data.setdefault("expected_status", self.report.status)
        return self.owner.post(self.url, data, follow=True)

    def test_complete_workflow_over_http(self):
        self.assertContains(self.post(form="status", new_status="needs_info"), "Status updated.")
        self.post(form="message", body="Which account did you use?", visibility="public")
        self.post(form="message", body="Probably valid; check logs", visibility="internal")
        self.assertContains(self.alice.get(self.researcher_url), "Which account did you use?")
        self.alice.post(self.researcher_url, {"body": "Account test-1."})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "triaging")
        refused = self.post(form="status", new_status="accepted")
        self.assertContains(refused, "Set the final severity")
        self.assertContains(
            self.post(form="severity", severity="critical", reason="Full takeover."), "Final severity saved."
        )
        self.post(form="status", new_status="accepted")
        self.post(form="status", new_status="resolved")
        self.post(form="status", new_status="closed")
        self.report.refresh_from_db()
        self.assertEqual((self.report.status, self.report.final_severity), ("closed", "critical"))
        page = self.alice.get(self.researcher_url)
        self.assertContains(page, "Critical")
        self.assertContains(page, "messages are disabled")
        self.assertNotContains(self.owner.get(self.url), 'value="status"')

    def test_internal_notes_and_emails_stay_private(self):
        self.post(form="message", body="INTERNAL-ONLY-TEXT", visibility="internal")
        researcher_page = self.alice.get(self.researcher_url)
        self.assertNotContains(researcher_page, "INTERNAL-ONLY-TEXT")
        triage_page = self.owner.get(self.url)
        self.assertContains(triage_page, "INTERNAL-ONLY-TEXT")
        self.assertContains(triage_page, "Alice")
        self.assertNotContains(triage_page, "alice@example.com")
        self.assertNotContains(self.owner.get(reverse("reports:triage")), "alice@example.com")

    def test_duplicate_shows_only_original_reference(self):
        original = submitted_report(self.w.bob, self.w.program, title="SECRET ORIGINAL TITLE")
        self.post(form="status", new_status="duplicate", reason="Same as earlier.", duplicate_of=original.pk)
        page = self.alice.get(self.researcher_url)
        self.assertContains(page, original.reference)
        self.assertNotContains(page, "SECRET ORIGINAL TITLE")
        self.assertNotContains(page, "Bob")

    def test_stale_and_invalid_forms(self):
        response = self.owner.post(
            self.url, {"form": "status", "new_status": "triaging", "expected_status": "accepted"}
        )
        self.assertContains(response, "changed since you opened")
        response = self.owner.post(
            self.url, {"form": "status", "new_status": "resolved", "expected_status": "submitted"}
        )
        self.assertContains(response, "Select a valid choice")
        response = self.owner.post(
            self.url, {"form": "status", "new_status": "rejected", "expected_status": "submitted"}
        )
        self.assertContains(response, "Give a reason")
        self.assertContains(self.owner.post(self.url, {"form": "severity"}), "This field is required")
        self.assertContains(
            self.owner.post(self.url, {"form": "message", "body": "", "visibility": "public"}), "required"
        )
        self.assertContains(self.owner.post(self.url, {"form": "nonsense"}, follow=True), "Unknown action.")
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "submitted")

    def test_queue_filters(self):
        accepted = move(
            self.w.owner, submitted_report(self.w.bob, self.w.program, title="Second"), "accepted"
        )
        queue = reverse("reports:triage")
        self.assertEqual(self.owner.get(queue, {"status": "accepted"}).context["page"].paginator.count, 1)
        self.assertEqual(self.owner.get(queue, {"severity": "high"}).context["page"][0], accepted)
        self.assertEqual(self.owner.get(queue, {"severity": "none"}).context["page"][0], self.report)
        self.assertEqual(self.owner.get(queue, {"status": "open"}).context["page"].paginator.count, 2)
        self.assertEqual(
            self.owner.get(queue, {"program": self.w.program.pk}).context["page"].paginator.count, 2
        )
        self.assertEqual(
            self.owner.get(queue, {"program": self.w.other_program.pk}).status_code, 200
        )  # invalid choice ignored

    def test_evidence_is_escaped(self):
        report = submitted_report(
            self.w.bob, self.w.program, title="<b>bold</b>", proof_of_concept="<script>alert(1)</script>"
        )
        page = self.owner.get(reverse("reports:triage_detail", args=[report.reference]))
        self.assertNotContains(page, "<script>alert(1)</script>")
        self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(page, "<b>bold</b>")

    def test_navigation_links(self):
        self.assertContains(self.owner.get(reverse("core:home")), reverse("reports:triage"))
        self.assertContains(self.alice.get(reverse("core:home")), reverse("reports:mine"))
        admin_home = self.as_user(self.admin).get(reverse("core:home"))
        self.assertNotContains(admin_home, f'href="{reverse("reports:mine")}"')


class EdgeCasePageTests(Base):
    def test_draft_of_paused_program_can_be_viewed_not_saved(self):
        program_services.change_status(
            self.w.owner, self.w.program, new_status="paused", expected_status="published"
        )
        alice = self.as_user(self.w.alice)
        url = reverse("reports:edit_draft", args=[self.draft.pk])
        self.assertContains(alice.get(url), "You can keep or delete this draft.")
        response = alice.post(url, {"title": "Changed", "action": "draft"})
        self.assertContains(response, "not accepting reports")
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.title, "Alice draft")

    def test_researcher_cannot_message_closed_report(self):
        closed = move(self.w.owner, self.report, "accepted", "resolved", "closed")
        response = self.as_user(self.w.alice).post(
            reverse("reports:detail", args=[closed.reference]), {"body": "Late"}
        )
        self.assertContains(response, "read-only")
        self.assertFalse(Message.objects.exists())

    def test_invalid_reply_form(self):
        response = self.as_user(self.w.alice).post(
            reverse("reports:detail", args=[self.report.reference]), {"body": ""}
        )
        self.assertContains(response, "This field is required")
