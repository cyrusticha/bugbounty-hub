"""The administrator area (Revision 4 Stage 8): access, account and program
suspension, temporary passwords, logged report views, audit log, categories."""

import re

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from accounts import services as account_services
from accounts.tests.helpers import PASSWORD
from audit.models import AuditLog
from programs import services as program_services
from programs.models import VulnerabilityCategory
from reports import services as report_services
from reports.forms import ReportForm
from reports.tests.helpers import World, move, report_data, submitted_report

LOGIN = reverse("accounts:login")


class Base(TestCase):
    def setUp(self):
        self.w = World()
        self.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.report = submitted_report(self.w.alice, self.w.program)
        self.draft = report_services.create_draft(self.w.bob, self.w.program, {"title": "Bob private draft"})

    def as_user(self, user):
        client = Client()
        if user is not None:
            client.force_login(user)
        return client

    def admin_urls(self):
        category = VulnerabilityCategory.objects.first()
        return [
            reverse("platform_admin:users"),
            reverse("platform_admin:user", args=[self.w.alice.pk]),
            reverse("platform_admin:organizations"),
            reverse("platform_admin:organization", args=[self.w.org.pk]),
            reverse("platform_admin:programs"),
            reverse("platform_admin:program", args=[self.w.program.pk]),
            reverse("platform_admin:reports"),
            reverse("platform_admin:report", args=[self.report.reference]),
            reverse("platform_admin:audit"),
            reverse("platform_admin:categories"),
            reverse("platform_admin:category", args=[category.pk]),
        ]


class AccessTests(Base):
    def test_matrix(self):
        for url in self.admin_urls():
            with self.subTest(url=url, user="visitor"):
                self.assertRedirects(Client().get(url), f"{LOGIN}?next={url}", fetch_redirect_response=False)
            for user in (self.w.alice, self.w.owner):
                with self.subTest(url=url, user=user):
                    self.assertEqual(self.as_user(user).get(url).status_code, 403)
                    self.assertEqual(
                        self.as_user(user).post(url, {"action": "suspend", "reason": "x"}).status_code, 403
                    )
            with self.subTest(url=url, user="admin"):
                self.assertEqual(self.as_user(self.admin).get(url).status_code, 200)
        self.w.alice.refresh_from_db()
        self.assertTrue(self.w.alice.is_active)

    def test_unknown_records_are_404(self):
        admin = self.as_user(self.admin)
        for url in (
            reverse("platform_admin:user", args=[9999]),
            reverse("platform_admin:program", args=[9999]),
            reverse("platform_admin:report", args=["BB-1999-00001"]),
            reverse("platform_admin:category", args=[9999]),
        ):
            with self.subTest(url=url):
                self.assertEqual(admin.get(url).status_code, 404)

    def test_navigation(self):
        page = self.as_user(self.admin).get(reverse("core:home"))
        for name in ("users", "organizations", "programs", "reports", "categories", "audit"):
            self.assertContains(page, reverse(f"platform_admin:{name}"))
        self.assertNotContains(
            self.as_user(self.w.alice).get(reverse("core:home")), reverse("platform_admin:users")
        )


class AccountTests(Base):
    def test_suspend_and_restore(self):
        alice_client = self.as_user(self.w.alice)
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:user", args=[self.w.alice.pk])
        self.assertContains(admin.post(url, {"action": "suspend", "reason": ""}), "This field is required")
        admin.post(url, {"action": "suspend", "reason": "Abusive messages."})
        self.w.alice.refresh_from_db()
        self.assertEqual(
            (self.w.alice.is_active, self.w.alice.suspended_reason), (False, "Abusive messages.")
        )
        # The open session ends on the next request and sign-in is refused.
        alice_client.get(reverse("dashboards:researcher"))
        self.assertRedirects(
            alice_client.get(reverse("dashboards:researcher")),
            f"{LOGIN}?next={reverse('dashboards:researcher')}",
            fetch_redirect_response=False,
        )
        response = Client().post(LOGIN, {"username": "alice@example.com", "password": PASSWORD})
        self.assertEqual(response.status_code, 200)  # form shown again, not signed in
        # Reports are kept.
        self.assertTrue(self.w.alice.reports.exists())
        entry = AuditLog.objects.filter(action="account.suspended").get()
        self.assertNotIn("Abusive", entry.summary)
        admin.post(url, {"action": "restore"})
        self.w.alice.refresh_from_db()
        self.assertEqual((self.w.alice.is_active, self.w.alice.suspended_reason), (True, ""))
        self.assertTrue(AuditLog.objects.filter(action="account.reactivated").exists())

    def test_refusals(self):
        other_admin = get_user_model().objects.create_superuser(
            email="root2@example.com", password=PASSWORD, display_name="Root 2"
        )
        for account in (self.admin, other_admin):
            with self.subTest(account=account), self.assertRaises(ValidationError):
                account_services.suspend_account(self.admin, account, reason="x")
            with self.assertRaises(ValidationError):
                account_services.set_temporary_password(self.admin, account)
        with self.assertRaises(PermissionDenied):
            account_services.suspend_account(self.w.owner, self.w.alice, reason="x")
        with self.assertRaises(ValidationError):
            account_services.restore_account(self.admin, self.w.alice)  # not suspended
        account_services.suspend_account(self.admin, self.w.alice, reason="x")
        with self.assertRaises(ValidationError):
            account_services.suspend_account(self.admin, self.w.alice, reason="again")
        with self.assertRaises(ValidationError):
            account_services.suspend_account(self.admin, self.w.bob, reason="x" * 2001)
        page = self.as_user(self.admin).get(reverse("platform_admin:user", args=[other_admin.pk]))
        self.assertContains(page, "managed from the command line")
        self.assertNotContains(page, 'value="suspend"')
        refused = self.as_user(self.admin).post(
            reverse("platform_admin:user", args=[other_admin.pk]),
            {"action": "suspend", "reason": "x"},
            follow=True,
        )
        self.assertContains(refused, "managed from the command line")
        unknown = self.as_user(self.admin).post(
            reverse("platform_admin:user", args=[self.w.bob.pk]), {"action": "x"}, follow=True
        )
        self.assertContains(unknown, "Unknown action.")

    def test_temporary_password(self):
        alice_client = self.as_user(self.w.alice)
        response = self.as_user(self.admin).post(
            reverse("platform_admin:user", args=[self.w.alice.pk]), {"action": "temporary_password"}
        )
        self.assertIn("no-store", response["Cache-Control"])
        password = re.search(r'user-select-all">([^<]+)</code>', response.content.decode()).group(1)
        self.assertGreaterEqual(len(password), 12)
        entry = AuditLog.objects.filter(action="account.temporary_password_set").get()
        self.assertNotIn(password, entry.summary)
        # The old session ended because the password changed.
        self.assertEqual(alice_client.get(reverse("dashboards:researcher")).status_code, 302)
        # Sign in with the temporary password; everything leads to the password page.
        client = Client()
        client.post(LOGIN, {"username": "alice@example.com", "password": password})
        change = reverse("accounts:password_change")
        for url in (reverse("dashboards:researcher"), reverse("programs:directory"), reverse("reports:mine")):
            with self.subTest(url=url):
                self.assertRedirects(client.get(url), change, fetch_redirect_response=False)
        self.assertEqual(client.get(change).status_code, 200)
        client.post(
            change,
            {
                "old_password": password,
                "new_password1": "a-new-long-passphrase",
                "new_password2": "a-new-long-passphrase",
            },
        )
        self.w.alice.refresh_from_db()
        self.assertFalse(self.w.alice.must_change_password)
        self.assertEqual(client.get(reverse("dashboards:researcher")).status_code, 200)

    def test_user_list_filters(self):
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:users")
        self.assertEqual(admin.get(url, {"q": "alice"}).context["page"].paginator.count, 1)
        account_services.suspend_account(self.admin, self.w.bob, reason="x")
        self.assertEqual(
            [u.email for u in admin.get(url, {"state": "suspended"}).context["page"]], ["bob@example.com"]
        )
        self.assertEqual(
            [u.email for u in admin.get(url, {"state": "admins"}).context["page"]], ["root@example.com"]
        )
        self.assertNotIn(self.w.bob, admin.get(url, {"state": "active"}).context["page"])


class ProgramSuspensionTests(Base):
    def test_suspend_hides_and_blocks(self):
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:program", args=[self.w.program.pk])
        self.assertContains(admin.post(url, {"action": "suspend", "reason": ""}), "This field is required")
        admin.post(url, {"action": "suspend", "reason": "Scope points at a third party."})
        self.w.program.refresh_from_db()
        self.assertTrue(self.w.program.is_suspended)
        directory = Client().get(reverse("programs:directory"))
        self.assertNotContains(directory, self.w.program.title)
        self.assertEqual(
            Client().get(reverse("programs:detail", args=[self.w.program.slug])).status_code, 404
        )
        self.assertIn("not accepting reports", report_services.reporting_refusal(self.w.bob, self.w.program))
        with self.assertRaises(ValidationError):  # Bob's earlier draft cannot be submitted
            data = report_data(self.w.program)
            report_services.submit(self.w.bob, self.draft, data, declaration=True)
        owner_page = self.as_user(self.w.owner).get(
            reverse("programs:edit_details", args=[self.w.program.slug])
        )
        self.assertContains(owner_page, "Scope points at a third party.")
        # Existing reports stay readable by their researcher.
        alice_page = self.as_user(self.w.alice).get(reverse("reports:detail", args=[self.report.reference]))
        self.assertEqual(alice_page.status_code, 200)
        admin.post(url, {"action": "restore"})
        self.w.program.refresh_from_db()
        self.assertFalse(self.w.program.is_suspended)
        self.assertContains(Client().get(reverse("programs:directory")), self.w.program.title)
        actions = list(
            AuditLog.objects.filter(action__startswith="program.s").values_list("action", flat=True)
        )
        self.assertIn("program.suspended", actions)
        self.assertTrue(AuditLog.objects.filter(action="program.restored").exists())

    def test_refusals(self):
        with self.assertRaises(PermissionDenied):
            program_services.suspend_program(self.w.owner, self.w.program, reason="x")
        with self.assertRaises(ValidationError):
            program_services.restore_program(self.admin, self.w.program)
        program_services.suspend_program(self.admin, self.w.program, reason="x")
        with self.assertRaises(ValidationError):
            program_services.suspend_program(self.admin, self.w.program, reason="again")
        with self.assertRaises(ValidationError):
            program_services.suspend_program(self.admin, self.w.other_program, reason="x" * 2001)
        refused = self.as_user(self.admin).post(
            reverse("platform_admin:program", args=[self.w.program.pk]),
            {"action": "suspend", "reason": "x"},
            follow=True,
        )
        self.assertContains(refused, "already suspended")
        unknown = self.as_user(self.admin).post(
            reverse("platform_admin:program", args=[self.w.program.pk]), {"action": "x"}, follow=True
        )
        self.assertContains(unknown, "Unknown action.")

    def test_program_list_filters(self):
        program_services.suspend_program(self.admin, self.w.other_program, reason="x")
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:programs")
        self.assertEqual(
            [p.title for p in admin.get(url, {"suspended": "yes"}).context["page"]], ["Other App"]
        )
        self.assertEqual([p.title for p in admin.get(url, {"q": "acme"}).context["page"]], ["Acme Web"])
        self.assertEqual(admin.get(url, {"status": "draft"}).context["page"].paginator.count, 0)


class OversightTests(Base):
    def test_report_views_are_logged_and_show_everything(self):
        report_services.add_message(self.w.owner, self.report, body="SECRET-NOTE", visibility="internal")
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:report", args=[self.report.reference])
        for _ in range(2):
            page = admin.get(url)
        self.assertContains(page, "SECRET-NOTE")
        self.assertContains(page, self.report.title)
        self.assertEqual(
            AuditLog.objects.filter(action="report.viewed_by_admin", actor=self.admin).count(), 2
        )

    def test_report_list_never_shows_drafts(self):
        admin = self.as_user(self.admin)
        page = admin.get(reverse("platform_admin:reports"))
        self.assertContains(page, self.report.reference)
        self.assertNotContains(page, "Bob private draft")
        self.assertEqual(
            admin.get(reverse("platform_admin:reports"), {"q": "zzz"}).context["page"].paginator.count, 0
        )
        rejected = move(self.w.owner, submitted_report(self.w.bob, self.w.program), "rejected", reason="No.")
        filtered = admin.get(reverse("platform_admin:reports"), {"status": "rejected"})
        self.assertEqual(list(filtered.context["page"]), [rejected])

    def test_organization_pages(self):
        admin = self.as_user(self.admin)
        self.assertEqual(
            admin.get(reverse("platform_admin:organizations"), {"q": "other"})
            .context["page"]
            .paginator.count,
            1,
        )
        page = admin.get(reverse("platform_admin:organization", args=[self.w.org.pk]))
        self.assertContains(page, "owner@example.com")  # administrators may see emails
        self.assertContains(page, "Acme Web")

    def test_audit_log_filters(self):
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:audit")
        everything = admin.get(url).context["page"].paginator.count
        self.assertGreater(everything, 0)
        submitted = admin.get(url, {"action": "report.submitted"})
        self.assertTrue(all(entry.action == "report.submitted" for entry in submitted.context["page"]))
        by_actor = admin.get(url, {"actor": "alice@"})
        self.assertTrue(all(entry.actor == self.w.alice for entry in by_actor.context["page"]))
        self.assertEqual(admin.get(url, {"date_from": "2999-01-01"}).context["page"].paginator.count, 0)
        self.assertEqual(admin.get(url, {"date_to": "2000-01-01"}).context["page"].paginator.count, 0)
        self.assertEqual(admin.get(url, {"date_from": "not-a-date", "action": "bogus"}).status_code, 200)


class CategoryTests(Base):
    def test_create_edit_retire(self):
        admin = self.as_user(self.admin)
        url = reverse("platform_admin:categories")
        admin.post(url, {"name": "Race condition", "group": "Logic", "cwe_ids": "CWE-362", "sort_order": 300})
        category = VulnerabilityCategory.objects.get(name="Race condition")
        duplicate = admin.post(url, {"name": "RACE CONDITION", "group": "Logic", "sort_order": 1})
        self.assertContains(duplicate, "already exists")
        detail = reverse("platform_admin:category", args=[category.pk])
        admin.post(
            detail,
            {
                "action": "save",
                "name": "Race conditions",
                "group": "Logic",
                "cwe_ids": "CWE-362",
                "sort_order": 300,
            },
        )
        category.refresh_from_db()
        self.assertEqual(category.name, "Race conditions")  # unused: fully editable
        admin.post(detail, {"action": "retire"})
        category.refresh_from_db()
        self.assertFalse(category.is_active)
        form = ReportForm(program=self.w.program)
        self.assertNotIn(category, form.fields["category"].queryset)
        admin.post(detail, {"action": "reactivate"})
        category.refresh_from_db()
        self.assertTrue(category.is_active)
        actions = set(
            AuditLog.objects.filter(action__startswith="category.").values_list("action", flat=True)
        )
        self.assertEqual(
            actions, {"category.created", "category.updated", "category.retired", "category.reactivated"}
        )

    def test_used_category_is_locked(self):
        category = self.report.category
        self.assertTrue(program_services.category_is_used(category))
        with self.assertRaisesMessage(ValidationError, "cannot change"):
            program_services.update_category(
                self.admin, category, name="Renamed", group=category.group, cwe_ids=category.cwe_ids
            )
        program_services.update_category(
            self.admin,
            category,
            name=category.name,
            group=category.group,
            cwe_ids=category.cwe_ids,
            description="Clarified",
            sort_order=category.sort_order,
        )
        category.refresh_from_db()
        self.assertEqual(category.description, "Clarified")
        page = self.as_user(self.admin).get(reverse("platform_admin:category", args=[category.pk]))
        self.assertContains(page, "Locked: reports use this category.")
        # A disabled field ignores a forged value.
        self.as_user(self.admin).post(
            reverse("platform_admin:category", args=[category.pk]),
            {"action": "save", "name": "Forged", "group": "Forged", "cwe_ids": "CWE-1", "sort_order": 1},
        )
        category.refresh_from_db()
        self.assertEqual(category.name, "Broken access control / IDOR")
        # Retiring keeps it on existing reports.
        program_services.set_category_active(self.admin, category, active=False)
        self.report.refresh_from_db()
        self.assertEqual(self.report.category, category)

    def test_refusals(self):
        category = VulnerabilityCategory.objects.get(name="Open redirect")
        with self.assertRaises(PermissionDenied):
            program_services.create_category(self.w.owner, name="X", group="Y")
        with self.assertRaises(ValidationError):
            program_services.update_category(self.admin, category, name="SQL injection")
        with self.assertRaises(ValidationError):
            program_services.set_category_active(self.admin, category, active=True)  # already active
        _, changed = program_services.update_category(self.admin, category, name=category.name)
        self.assertFalse(changed)
        page = self.as_user(self.admin).post(
            reverse("platform_admin:category", args=[category.pk]), {"action": "save", "name": ""}
        )
        self.assertContains(page, "This field is required")
        refused = self.as_user(self.admin).post(
            reverse("platform_admin:category", args=[category.pk]), {"action": "reactivate"}, follow=True
        )
        self.assertContains(refused, "already active")
