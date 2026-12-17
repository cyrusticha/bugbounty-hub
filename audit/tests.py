from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase
from django.urls import reverse

from audit.admin import AuditLogAdmin
from audit.models import AuditLog, AuditLogImmutableError
from audit.services import client_ip, record_event

User = get_user_model()
PASSWORD = "correct-horse-battery-staple"


class RecordEventTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="alice@example.com", password=PASSWORD, display_name="Alice"
        )

    def test_records_actor_target_and_ip(self):
        request = RequestFactory().get("/", REMOTE_ADDR="192.0.2.10")
        entry = record_event(
            "test.event", actor=self.user, target=self.user, summary="Hello", request=request
        )
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.target_type, "accounts.user")
        self.assertEqual(entry.target_id, str(self.user.pk))
        self.assertEqual(entry.ip_address, "192.0.2.10")
        self.assertIsNotNone(entry.created_at)

    def test_anonymous_actor_and_no_request(self):
        entry = record_event("test.event", actor=AnonymousUser())
        self.assertIsNone(entry.actor)
        self.assertIsNone(entry.ip_address)
        self.assertEqual(entry.target_type, "")

    def test_invalid_ip_ignored(self):
        request = RequestFactory().get("/", REMOTE_ADDR="not-an-ip")
        self.assertIsNone(client_ip(request))

    def test_summary_truncated(self):
        self.assertEqual(len(record_event("test.event", summary="x" * 400).summary), 255)

    def test_entry_survives_if_actor_removed(self):
        # Users are never deleted in normal use (they are deactivated), but the
        # audit row must survive if one ever is.
        entry = record_event("test.event", actor=self.user)
        User.objects.filter(pk=self.user.pk).delete()
        self.assertTrue(AuditLog.objects.filter(pk=entry.pk, actor__isnull=True).exists())


class AppendOnlyTests(TestCase):
    def setUp(self):
        self.entry = record_event("test.event", summary="Original")

    def test_instance_cannot_be_updated(self):
        self.entry.summary = "Changed"
        with self.assertRaises(AuditLogImmutableError):
            self.entry.save()
        self.assertEqual(AuditLog.objects.get(pk=self.entry.pk).summary, "Original")

    def test_instance_cannot_be_deleted(self):
        with self.assertRaises(AuditLogImmutableError):
            self.entry.delete()
        self.assertTrue(AuditLog.objects.filter(pk=self.entry.pk).exists())

    def test_queryset_update_and_delete_refused(self):
        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.all().update(summary="Changed")
        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.filter(pk=self.entry.pk).delete()
        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.bulk_update([self.entry], ["summary"])
        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.update_or_create(pk=self.entry.pk, defaults={"summary": "Changed"})
        self.assertEqual(AuditLog.objects.get(pk=self.entry.pk).summary, "Original")

    def test_admin_is_read_only(self):
        model_admin = AuditLogAdmin(AuditLog, admin.site)
        request = RequestFactory().get("/")
        request.user = User.objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, self.entry))
        self.assertFalse(model_admin.has_delete_permission(request, self.entry))
        self.assertIsNone(model_admin.actions)

    def test_admin_change_page_cannot_modify(self):
        User.objects.create_superuser(email="root@example.com", password=PASSWORD, display_name="Root")
        self.client.force_login(User.objects.get(email="root@example.com"))
        url = reverse("admin:audit_auditlog_change", args=[self.entry.pk])
        self.assertEqual(self.client.get(url).status_code, 200)  # view-only page
        self.client.post(url, {"summary": "Changed"})
        delete_url = reverse("admin:audit_auditlog_delete", args=[self.entry.pk])
        self.assertEqual(self.client.post(delete_url, {"post": "yes"}).status_code, 403)
        self.assertEqual(AuditLog.objects.get(pk=self.entry.pk).summary, "Original")


class SignInAuditTests(TestCase):
    def test_failed_sign_in_for_unknown_email_stores_no_email_or_password(self):
        self.client.post(
            reverse("accounts:login"), {"username": "secret-typo@example.com", "password": "hunter2-pass"}
        )
        entry = AuditLog.objects.get(action="auth.login_failed")
        self.assertEqual(entry.target_id, "")
        self.assertEqual(entry.summary, "Failed sign-in for unknown account")
        for field in ("summary", "target_id", "target_type", "action"):
            value = getattr(entry, field)
            self.assertNotIn("secret-typo", value)
            self.assertNotIn("hunter2", value)

    def test_failed_sign_in_for_known_account_targets_it(self):
        user = User.objects.create_user(email="alice@example.com", password=PASSWORD, display_name="Alice")
        self.client.post(
            reverse("accounts:login"), {"username": "ALICE@example.com", "password": "wrong-one-123"}
        )
        entry = AuditLog.objects.get(action="auth.login_failed")
        self.assertEqual(entry.target_id, str(user.pk))
        self.assertIsNone(entry.actor)
