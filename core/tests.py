import re
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

TEMPLATE_DIRS = [Path(settings.BASE_DIR) / "templates", *Path(settings.BASE_DIR).glob("*/templates")]


class SettingsTests(SimpleTestCase):
    def test_time_zone(self):
        self.assertEqual(settings.TIME_ZONE, "Africa/Douala")
        self.assertTrue(settings.USE_TZ)

    def test_sqlite_configuration(self):
        db = settings.DATABASES["default"]
        self.assertEqual(db["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(db["OPTIONS"]["transaction_mode"], "IMMEDIATE")
        self.assertEqual(db["OPTIONS"]["timeout"], 20)
        self.assertFalse(db["ATOMIC_REQUESTS"])

    def test_argon2_is_default_hasher(self):
        self.assertEqual(settings.PASSWORD_HASHERS[0], "django.contrib.auth.hashers.Argon2PasswordHasher")

    def test_minimum_password_length_is_12(self):
        validator = next(
            v for v in settings.AUTH_PASSWORD_VALIDATORS if v["NAME"].endswith("MinimumLengthValidator")
        )
        self.assertEqual(validator["OPTIONS"]["min_length"], 12)

    def test_csp_is_enforced(self):
        """Stage 9 / G5: the policy is enforced; report-only is off."""
        self.assertIsNotNone(settings.CONTENT_SECURITY_POLICY)
        self.assertIsNone(settings.CONTENT_SECURITY_POLICY_REPORT_ONLY)


class DatabaseConnectionTests(TestCase):
    def test_connection_uses_immediate_transactions(self):
        self.assertEqual(connection.vendor, "sqlite")
        self.assertEqual(connection.transaction_mode, "IMMEDIATE")

    def test_foreign_keys_enforced(self):
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA foreign_keys")
            self.assertEqual(cursor.fetchone()[0], 1)


class SecurityHeaderTests(TestCase):
    def setUp(self):
        self.response = self.client.get(reverse("core:home"))

    def test_basic_security_headers(self):
        r = self.response
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r["Referrer-Policy"], "same-origin")
        self.assertEqual(r["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertEqual(r["X-Frame-Options"], "DENY")

    def test_csp_enforced_header_and_no_report_only_header(self):
        self.assertIn("Content-Security-Policy", self.response)
        self.assertNotIn("Content-Security-Policy-Report-Only", self.response)

    def test_csp_policy_directives(self):
        policy = self.response["Content-Security-Policy"]
        directives = {part.split()[0]: part.split()[1:] for part in policy.split("; ")}
        self.assertEqual(directives["default-src"], ["'self'"])
        self.assertEqual(directives["script-src"][0], "'self'")
        self.assertRegex(directives["script-src"][1], r"^'nonce-[A-Za-z0-9+/=]+'$")
        self.assertEqual(directives["style-src"], ["'self'"])
        self.assertEqual(directives["img-src"], ["'self'", "data:"])
        self.assertEqual(directives["object-src"], ["'none'"])
        self.assertEqual(directives["base-uri"], ["'self'"])
        self.assertEqual(directives["frame-ancestors"], ["'none'"])
        self.assertEqual(directives["form-action"], ["'self'"])
        self.assertEqual(directives["report-uri"], ["/csp-report/"])
        self.assertNotIn("'unsafe-inline'", policy)
        self.assertNotIn("'unsafe-eval'", policy)

    def test_script_nonce_matches_header(self):
        policy = self.response["Content-Security-Policy"]
        nonce = re.search(r"'nonce-([^']+)'", policy).group(1)
        html = self.response.content.decode()
        scripts = re.findall(r"<script\b[^>]*>", html)
        self.assertEqual(len(scripts), 2)
        for tag in scripts:
            self.assertIn(f'nonce="{nonce}"', tag)

    def test_nonce_differs_per_request(self):
        first = self.response["Content-Security-Policy"]
        second = self.client.get(reverse("core:home"))["Content-Security-Policy"]
        self.assertNotEqual(first, second)

    def test_session_and_csrf_cookie_settings(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertEqual(settings.CSRF_COOKIE_SAMESITE, "Lax")


class BaseLayoutTests(TestCase):
    def test_home_uses_base_layout(self):
        response = self.client.get(reverse("core:home"))
        self.assertTemplateUsed(response, "base.html")
        self.assertTemplateUsed(response, "core/home.html")
        self.assertContains(response, '<html lang="en">')
        self.assertContains(response, 'name="viewport"')
        self.assertContains(response, 'href="#main"')
        self.assertContains(response, '<main id="main"')
        self.assertContains(response, 'aria-current="page"')

    def test_bootstrap_served_locally(self):
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, "/static/vendor/bootstrap-5.3.9/css/bootstrap.min.css")
        self.assertContains(response, "/static/vendor/bootstrap-5.3.9/js/bootstrap.bundle.min.js")
        self.assertNotContains(response, "cdn.")
        self.assertNotContains(response, "https://")

    def test_bootstrap_files_are_version_5_3_9(self):
        base = Path(settings.BASE_DIR) / "static" / "vendor" / "bootstrap-5.3.9"
        for name in ("css/bootstrap.min.css", "js/bootstrap.bundle.min.js"):
            head = (base / name).read_text(encoding="utf-8")[:300]
            self.assertIn("Bootstrap", head)
            self.assertIn("v5.3.9", head)

    def test_favicon_is_linked_and_served_locally(self):
        # Without it every page view also costs the browser a 404 for /favicon.ico.
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, 'rel="icon" href="/static/img/favicon.svg"')
        self.assertTrue((Path(settings.BASE_DIR) / "static" / "img" / "favicon.svg").is_file())

    def test_unknown_page_returns_404(self):
        self.assertEqual(self.client.get("/does-not-exist/").status_code, 404)


class TemplateHygieneTests(SimpleTestCase):
    """No inline JavaScript, event handlers, javascript: links or style attributes (CSP-ready)."""

    def template_files(self):
        files = [p for d in TEMPLATE_DIRS for p in d.rglob("*.html")]
        self.assertTrue(files)
        return files

    def test_no_inline_script_code(self):
        for path in self.template_files():
            for match in re.finditer(
                r"<script\b([^>]*)>(.*?)</script>", path.read_text(encoding="utf-8"), re.S
            ):
                attrs, body = match.groups()
                self.assertIn("src=", attrs, f"Inline script in {path}")
                self.assertEqual(body.strip(), "", f"Inline script code in {path}")

    def test_no_event_handlers_style_attributes_or_javascript_urls(self):
        pattern = re.compile(r"\son[a-z]+\s*=|\sstyle\s*=|javascript:", re.I)
        for path in self.template_files():
            self.assertIsNone(pattern.search(path.read_text(encoding="utf-8")), f"Found in {path}")


class CspReportTests(TestCase):
    url = "/csp-report/"

    def post(self, body, content_type="application/csp-report"):
        return self.client.post(self.url, body, content_type=content_type)

    def test_logs_a_short_line_and_stores_nothing(self):
        from audit.models import AuditLog

        report = {
            "csp-report": {
                "document-uri": "http://127.0.0.1:8000/programs/",
                "violated-directive": "script-src",
                "blocked-uri": "inline",
                "source-file": "x" * 500 + "\n\x00evil",
            }
        }
        import json

        with self.assertLogs("csp", level="WARNING") as logs:
            response = self.post(json.dumps(report))
        self.assertEqual(response.status_code, 204)
        line = logs.output[0]
        self.assertIn("violated-directive=script-src", line)
        self.assertNotIn("\n", line.split("CSP violation: ")[1])
        self.assertLess(len(line), 1200)
        self.assertFalse(AuditLog.objects.exists())

    def test_needs_no_csrf_token(self):
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        response = client.post(self.url, '{"csp-report": {}}', content_type="application/csp-report")
        self.assertEqual(response.status_code, 204)

    def test_refuses_bad_input(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.post("not json").status_code, 400)
        self.assertEqual(self.post('["a list"]').status_code, 400)
        self.assertEqual(self.post('{"other": 1}').status_code, 400)
        self.assertEqual(self.post('{"csp-report": {"a": "' + "x" * 20000 + '"}}').status_code, 413)
