import os
import subprocess
import sys
import textwrap

from django.conf import settings
from django.contrib import admin
from django.test import RequestFactory, SimpleTestCase, TestCase

from accounts.admin import UserAdmin
from accounts.models import User

from .helpers import make_user


class DevelopmentAdminTests(TestCase):
    def test_admin_enabled_in_development_at_non_default_url(self):
        self.assertTrue(settings.ENABLE_DJANGO_ADMIN)
        self.assertIn("django.contrib.admin", settings.INSTALLED_APPS)
        self.assertEqual(settings.DJANGO_ADMIN_URL, "dev-admin/")
        self.assertEqual(self.client.get("/admin/").status_code, 404)
        response = self.client.get("/dev-admin/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dev-admin/login/", response["Location"])

    def test_non_staff_user_cannot_use_admin(self):
        self.client.force_login(make_user())
        response = self.client.get("/dev-admin/")
        self.assertEqual(response.status_code, 302)

    def test_user_admin_cannot_add_delete_or_grant_admin_rights(self):
        model_admin = UserAdmin(User, admin.site)
        request = RequestFactory().get("/")
        request.user = make_user(
            email="root@example.com", display_name="Root", is_staff=True, is_superuser=True
        )
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))
        for field in ("email", "is_staff", "is_superuser"):
            self.assertIn(field, model_admin.readonly_fields)


class DeploymentSettingsTests(SimpleTestCase):
    """Loads the deployment settings in a separate Python process."""

    def test_admin_absent_in_deployment(self):
        script = textwrap.dedent(
            """
            import django
            from django.conf import settings
            from django.urls import Resolver404, resolve
            django.setup()
            assert settings.ENABLE_DJANGO_ADMIN is False
            assert "django.contrib.admin" not in settings.INSTALLED_APPS
            for path in ("/dev-admin/", "/admin/"):
                try:
                    resolve(path)
                except Resolver404:
                    pass
                else:
                    raise SystemExit("admin URL resolved: " + path)
            print("OK")
            """
        )
        env = {
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "config.settings.deployment",
            "DJANGO_ALLOWED_HOSTS": "bugbounty.example",
        }
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-c", script],
            cwd=settings.BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")
