"""Suspension and reactivation through the development admin site are audited."""

from unittest import mock

from django.contrib import admin
from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from accounts.admin import UserAdmin
from audit.models import AuditLog

from .helpers import PASSWORD, make_user

User = get_user_model()
AUDIT_FIELDS = ("action", "target_type", "target_id", "summary")
REASON = "Spam reports; contact 555-0100"


def account_events():
    return AuditLog.objects.filter(action__in=["account.suspended", "account.reactivated"])


class SuspensionAuditTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.researcher = make_user(email="researcher@example.com", display_name="Researcher")
        self.client.force_login(self.admin_user)
        self.url = reverse("admin:accounts_user_change", args=[self.researcher.pk])

    def save(self, user=None, client=None, **fields):
        user = user or self.researcher
        user.refresh_from_db()
        data = {
            "display_name": fields.get("display_name", user.display_name),
            "bio": fields.get("bio", user.bio),
            "suspended_reason": fields.get("suspended_reason", user.suspended_reason),
            "_save": "Save",
        }
        if fields.get("is_active", user.is_active):
            data["is_active"] = "on"
        url = reverse("admin:accounts_user_change", args=[user.pk])
        return (client or self.client).post(url, data)

    def test_suspension_recorded_once_with_actor_target_and_ip(self):
        response = self.save(is_active=False, suspended_reason=REASON)
        self.assertEqual(response.status_code, 302)
        self.researcher.refresh_from_db()
        self.assertFalse(self.researcher.is_active)
        entry = account_events().get()
        self.assertEqual(entry.action, "account.suspended")
        self.assertEqual(entry.actor, self.admin_user)
        self.assertEqual(entry.target_type, "accounts.user")
        self.assertEqual(entry.target_id, str(self.researcher.pk))
        self.assertEqual(entry.ip_address, "127.0.0.1")
        self.assertEqual(entry.summary, "Account suspended by an administrator")

    def test_reactivation_recorded_once(self):
        self.save(is_active=False)
        self.save(is_active=True, suspended_reason="")
        self.researcher.refresh_from_db()
        self.assertTrue(self.researcher.is_active)
        self.assertEqual(
            list(account_events().order_by("id").values_list("action", flat=True)),
            ["account.suspended", "account.reactivated"],
        )
        entry = account_events().get(action="account.reactivated")
        self.assertEqual(entry.actor, self.admin_user)
        self.assertEqual(entry.target_id, str(self.researcher.pk))
        self.assertEqual(entry.summary, "Account reactivated by an administrator")

    def test_saving_suspended_account_again_adds_nothing(self):
        self.save(is_active=False)
        self.save()
        self.save(bio="Still suspended")
        self.assertEqual(account_events().count(), 1)

    def test_other_field_changes_add_nothing(self):
        self.save(display_name="Renamed", bio="New bio")
        self.researcher.refresh_from_db()
        self.assertEqual(self.researcher.display_name, "Renamed")
        self.save(is_active=False)
        self.save(bio="Edited while suspended")
        self.assertEqual(account_events().count(), 1)

    def test_unchanged_save_of_active_account_adds_nothing(self):
        self.save()
        self.assertFalse(account_events().exists())

    def test_no_sensitive_values_in_audit_entries(self):
        self.save(is_active=False, suspended_reason=REASON)
        self.save(is_active=True)
        self.researcher.refresh_from_db()
        sensitive = [
            REASON,
            "555-0100",
            self.researcher.email,
            "Researcher",
            self.researcher.password,
            PASSWORD,
        ]
        for entry in AuditLog.objects.all():
            for field in AUDIT_FIELDS:
                value = getattr(entry, field)
                for text in sensitive:
                    self.assertNotIn(text, value, f"{text!r} found in {entry.action}.{field}")

    def test_non_staff_user_cannot_suspend(self):
        client = Client()
        client.force_login(make_user(email="other@example.com", display_name="Other"))
        response = self.save(client=client, is_active=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dev-admin/login/", response["Location"])
        self.researcher.refresh_from_db()
        self.assertTrue(self.researcher.is_active)
        self.assertFalse(account_events().exists())

    def test_staff_without_change_permission_cannot_suspend(self):
        staff = make_user(email="staff@example.com", display_name="Staff", is_staff=True)
        client = Client()
        client.force_login(staff)
        response = self.save(client=client, is_active=False)
        self.assertEqual(response.status_code, 403)
        self.researcher.refresh_from_db()
        self.assertTrue(self.researcher.is_active)
        self.assertFalse(account_events().exists())

    def test_failed_audit_write_rolls_back_suspension(self):
        with (
            mock.patch("accounts.admin.record_event", side_effect=RuntimeError("audit unavailable")),
            self.assertRaises(RuntimeError),
        ):
            self.save(is_active=False)
        self.researcher.refresh_from_db()
        self.assertTrue(self.researcher.is_active)
        self.assertFalse(account_events().exists())

    def test_suspended_researcher_session_ends_on_next_request(self):
        researcher_client = Client()
        researcher_client.force_login(self.researcher)
        self.assertEqual(researcher_client.get(reverse("accounts:profile")).status_code, 200)
        self.save(is_active=False)
        response = researcher_client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, researcher_client.session)
        self.assertContains(response, "You have been signed out.")
        ended = AuditLog.objects.get(action="auth.session_ended_inactive")
        self.assertEqual(ended.target_id, str(self.researcher.pk))
        self.assertIn(SESSION_KEY, self.client.session)  # the administrator is unaffected


class SelfSuspensionTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.client.force_login(self.admin_user)
        self.url = reverse("admin:accounts_user_change", args=[self.admin_user.pk])

    def test_is_active_read_only_on_own_record_only(self):
        model_admin = UserAdmin(User, admin.site)
        request = RequestFactory().get("/")
        request.user = self.admin_user
        other = make_user()
        self.assertIn("is_active", model_admin.get_readonly_fields(request, self.admin_user))
        self.assertNotIn("is_active", model_admin.get_readonly_fields(request, other))
        self.assertNotIn("is_active", model_admin.get_readonly_fields(request, None))

    def test_own_change_page_has_no_is_active_checkbox(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="is_active"')

    def test_posting_is_active_off_for_self_is_ignored(self):
        response = self.client.post(
            self.url,
            {"display_name": "Root", "bio": "Edited", "suspended_reason": "", "_save": "Save"},
        )
        self.assertEqual(response.status_code, 302)
        self.admin_user.refresh_from_db()
        self.assertTrue(self.admin_user.is_active)
        self.assertEqual(self.admin_user.bio, "Edited")
        self.assertFalse(account_events().exists())
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)

    def test_another_administrator_can_still_be_suspended(self):
        second = User.objects.create_superuser(
            email="second@example.com", password=PASSWORD, display_name="Two"
        )
        response = self.client.post(
            reverse("admin:accounts_user_change", args=[second.pk]),
            {"display_name": "Two", "bio": "", "suspended_reason": "", "_save": "Save"},
        )
        self.assertEqual(response.status_code, 302)
        second.refresh_from_db()
        self.assertFalse(second.is_active)
        self.assertEqual(account_events().get().target_id, str(second.pk))
