"""Demo reset safety (NFR-06), registration rate limiting (risk list) and the
landing page."""

import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.tests.helpers import make_user
from audit.models import AuditLog
from core.management.commands import reset_demo


def database(name, engine="django.db.backends.sqlite3"):
    return {
        "default": {
            **__import__("django.conf").conf.settings.DATABASES["default"],
            "NAME": name,
            "ENGINE": engine,
        }
    }


class ResetDemoSafetyTests(TestCase):
    def run_command(self, *args):
        call_command("reset_demo", *args, stdout=StringIO())

    def test_refuses_without_debug(self):
        with self.assertRaisesMessage(CommandError, "only runs with DEBUG on"):
            self.run_command("--yes")

    @override_settings(DEBUG=True)
    def test_refuses_the_real_development_database(self):
        for name in ("C:/project/db.sqlite3", "db.sqlite3", "C:/project/demo.sqlite3.bak", "demo-db.sqlite3"):
            with self.subTest(name=name), mock.patch.object(reset_demo.settings, "DATABASES", database(name)):
                with self.assertRaisesMessage(CommandError, "only resets a separate demo database"):
                    self.run_command("--yes")

    @override_settings(DEBUG=True)
    def test_refuses_other_database_engines(self):
        with mock.patch.object(
            reset_demo.settings, "DATABASES", database("demo.sqlite3", "django.db.backends.postgresql")
        ):
            with self.assertRaisesMessage(CommandError, "only resets a separate demo database"):
                self.run_command("--yes")

    @override_settings(DEBUG=True)
    def test_needs_yes(self):
        with mock.patch.object(reset_demo.settings, "DATABASES", database("C:/x/demo.sqlite3")):
            with self.assertRaisesMessage(CommandError, "Run it with --yes"):
                self.run_command()

    @override_settings(DEBUG=True)
    def test_rebuilds_only_the_demo_file(self):
        with tempfile.TemporaryDirectory() as folder:
            demo = Path(folder) / "my-demo.sqlite3"
            other = Path(folder) / "db.sqlite3"
            for path in (demo, Path(f"{demo}-journal"), other):
                path.write_text("old")
            calls = []
            with (
                mock.patch.object(reset_demo.settings, "DATABASES", database(str(demo))),
                mock.patch.object(
                    reset_demo, "call_command", side_effect=lambda name, **kw: calls.append(name)
                ),
                mock.patch.object(reset_demo.connections, "close_all"),
            ):
                self.run_command("--yes")
            self.assertFalse(demo.exists())
            self.assertFalse(Path(f"{demo}-journal").exists())
            self.assertEqual(other.read_text(), "old")  # the other database is untouched
            self.assertEqual(calls, ["migrate", "seed_demo"])


@override_settings(REGISTRATION_LIMIT=3)
class RegistrationRateLimitTests(TestCase):
    url = reverse("accounts:register")

    def register(self, number, ip="203.0.113.5"):
        client = Client(REMOTE_ADDR=ip)
        return client.post(
            self.url,
            {
                "display_name": f"User {number}",
                "email": f"user{number}@example.com",
                "password1": "a-long-enough-passphrase",
                "password2": "a-long-enough-passphrase",
            },
        )

    def test_limit_per_address_and_window(self):
        for number in range(3):
            self.assertEqual(self.register(number).status_code, 302)
        refused = self.register(99)
        self.assertEqual(refused.status_code, 429)
        self.assertContains(refused, "Too many new accounts", status_code=429)
        self.assertFalse(
            AuditLog.objects.filter(action="account.registered", summary__icontains="99").exists()
        )
        from accounts.models import User

        self.assertFalse(User.objects.filter(email="user99@example.com").exists())
        entry = AuditLog.objects.get(action="account.registration_limited")
        self.assertEqual(entry.ip_address, "203.0.113.5")
        self.assertNotIn("user99", entry.summary)
        # Another address is not affected.
        self.assertEqual(self.register(100, ip="198.51.100.7").status_code, 302)
        # Once the window has passed, the first address may register again.
        from datetime import timedelta

        from django.utils import timezone

        later = timezone.now() + timedelta(hours=1, minutes=1)
        with mock.patch("accounts.views.timezone.now", return_value=later):
            self.assertEqual(self.register(101).status_code, 302)

    def test_viewing_the_form_is_never_limited(self):
        for number in range(3):
            self.register(number)
        self.assertEqual(Client(REMOTE_ADDR="203.0.113.5").get(self.url).status_code, 200)


class LandingPageTests(TestCase):
    def test_numbers_and_newest_programs(self):
        from reports.tests.helpers import World, submitted_report

        world = World()
        submitted_report(world.alice, world.program)
        page = self.client.get(reverse("core:home"))
        self.assertEqual((page.context["program_count"], page.context["organization_count"]), (2, 2))
        self.assertEqual(page.context["report_count"], 1)
        self.assertContains(page, "Acme Web")
        self.assertContains(page, reverse("accounts:register"))
        signed_in = Client()
        signed_in.force_login(make_user(email="z@example.com", display_name="Z"))
        self.assertContains(signed_in.get(reverse("core:home")), reverse("dashboards:researcher"))
