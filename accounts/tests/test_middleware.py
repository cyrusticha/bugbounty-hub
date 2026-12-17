from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditLog

from .helpers import make_user

User = get_user_model()


class ActiveAccountMiddlewareTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def deactivate(self):
        # Simulates an administrator suspending the account while the user is signed in.
        User.objects.filter(pk=self.user.pk).update(is_active=False)

    def test_active_user_keeps_session(self):
        self.client.get(reverse("core:home"))
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertFalse(AuditLog.objects.filter(action="auth.session_ended_inactive").exists())

    def test_public_page_request_ends_session_of_deactivated_user(self):
        self.assertIn(SESSION_KEY, self.client.session)
        self.deactivate()
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_session_cleared_on_next_request(self):
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)
        self.deactivate()
        response = self.client.get(reverse("core:home"))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertContains(response, "You have been signed out.")
        entry = AuditLog.objects.get(action="auth.session_ended_inactive")
        self.assertEqual(entry.target_id, str(self.user.pk))

    def test_protected_page_refused_after_deactivation(self):
        self.deactivate()
        response = self.client.get(reverse("accounts:profile"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("accounts:login")))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_post_refused_after_deactivation(self):
        self.deactivate()
        self.client.post(reverse("accounts:profile"), {"display_name": "Hacked", "bio": ""})
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Alice")

    def test_reactivated_user_must_sign_in_again(self):
        self.deactivate()
        self.client.get(reverse("core:home"))
        User.objects.filter(pk=self.user.pk).update(is_active=True)
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 302)
