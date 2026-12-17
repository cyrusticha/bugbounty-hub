from io import StringIO

from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.lockout import lockout_username
from audit.models import AuditLog

from .helpers import PASSWORD, make_user

LOGIN = reverse("accounts:login")
IP_A = "10.0.0.1"
IP_B = "10.0.0.2"


class LockoutTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def attempt(self, email="alice@example.com", password="wrong-password-x", ip=IP_A):
        self.client.logout()
        return self.client.post(LOGIN, {"username": email, "password": password}, REMOTE_ADDR=ip)

    def fail(self, times, **kwargs):
        return [self.attempt(**kwargs) for _ in range(times)]

    def test_settings_match_approved_plan(self):
        self.assertEqual(settings.AXES_FAILURE_LIMIT, 5)
        self.assertEqual(settings.AXES_LOCKOUT_PARAMETERS, [["username", "ip_address"]])
        self.assertEqual(settings.AXES_COOLOFF_TIME.total_seconds(), 15 * 60)
        self.assertEqual(settings.AXES_USERNAME_FORM_FIELD, "username")
        self.assertTrue(settings.AXES_RESET_ON_SUCCESS)
        self.assertTrue(settings.AXES_DISABLE_ACCESS_LOG)
        self.assertFalse(settings.AXES_ENABLE_ACCESS_FAILURE_LOG)

    def test_four_failures_do_not_lock(self):
        responses = self.fail(4)
        self.assertTrue(all(r.status_code == 200 for r in responses))
        self.assertEqual(self.attempt(password=PASSWORD).status_code, 302)

    def test_fifth_failure_locks_and_correct_password_is_then_refused(self):
        responses = self.fail(5)
        self.assertEqual(responses[-1].status_code, 429)
        self.assertTemplateUsed(responses[-1], "accounts/locked_out.html")
        locked = self.attempt(password=PASSWORD)
        self.assertEqual(locked.status_code, 429)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_email_case_is_counted_together(self):
        self.fail(2, email="ALICE@example.com")
        self.fail(2, email=" Alice@Example.COM ")
        self.assertEqual(self.attempt(email="alice@example.com").status_code, 429)
        self.assertEqual(set(AccessAttempt.objects.values_list("username", flat=True)), {"alice@example.com"})

    def test_same_email_from_another_ip_is_not_locked(self):
        self.fail(5, ip=IP_A)
        self.assertEqual(self.attempt(password=PASSWORD, ip=IP_B).status_code, 302)

    def test_other_email_from_same_ip_is_not_locked(self):
        make_user(email="bob@example.com", display_name="Bob")
        self.fail(5, ip=IP_A)
        self.assertEqual(self.attempt(email="bob@example.com", password=PASSWORD, ip=IP_A).status_code, 302)

    def test_unknown_email_locks_the_same_way(self):
        responses = self.fail(5, email="nobody@example.com")
        self.assertEqual(responses[-1].status_code, 429)

    def test_successful_sign_in_resets_the_count(self):
        self.fail(4)
        self.assertEqual(self.attempt(password=PASSWORD).status_code, 302)
        responses = self.fail(4)
        self.assertTrue(all(r.status_code == 200 for r in responses))

    def test_only_access_attempt_records_are_written(self):
        self.fail(5)
        self.attempt(password=PASSWORD, ip=IP_B)
        self.assertTrue(AccessAttempt.objects.exists())
        self.assertFalse(AccessLog.objects.exists())
        self.assertFalse(AccessFailureLog.objects.exists())

    def test_lockout_is_audited_without_password(self):
        self.fail(5)
        lockout = AuditLog.objects.get(action="auth.lockout")
        self.assertEqual(lockout.target_id, str(self.user.pk))
        self.assertEqual(lockout.ip_address, IP_A)
        for entry in AuditLog.objects.all():
            self.assertNotIn("wrong-password-x", entry.summary)

    def test_unlock_command_clears_lockout_and_is_audited(self):
        self.fail(5)
        out = StringIO()
        call_command("unlock_account", "ALICE@Example.com", stdout=out)
        self.assertIn("alice@example.com", out.getvalue())
        self.assertEqual(self.attempt(password=PASSWORD).status_code, 302)
        reset = AuditLog.objects.get(action="auth.lockout_reset")
        self.assertEqual(reset.target_id, str(self.user.pk))

    def test_lockout_page_does_not_reveal_account_existence(self):
        known = self.fail(5)[-1].content.decode()
        unknown = self.fail(5, email="nobody@example.com", ip=IP_B)[-1].content.decode()
        self.assertNotIn("alice@example.com", known)
        self.assertNotIn("nobody@example.com", unknown)


class LockoutUsernameTests(TestCase):
    def test_normalises_credentials(self):
        self.assertEqual(lockout_username(None, {"username": " Bob@Example.COM "}), "bob@example.com")

    def test_falls_back_to_post_data(self):
        from django.test import RequestFactory

        request = RequestFactory().post("/", {"username": "Carol@Example.com"})
        self.assertEqual(lockout_username(request, None), "carol@example.com")
