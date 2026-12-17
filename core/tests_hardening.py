"""Hardening checks over every page (Revision 4 Stage 9, sections 2.7 and 2.8,
NFR-03, NFR-11): enforced CSP and security headers on every response, friendly
error pages without technical details, and an automated accessibility pass."""

import re
from html.parser import HTMLParser

from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from django.views import defaults

from core.tests_permission_matrix import USERS, MatrixFixtures

LABELLED_TAGS = {"input", "select", "textarea"}
UNLABELLED_TYPES = {"hidden", "submit", "button", "reset", "image"}


class PageAudit(HTMLParser):
    """Collects what the accessibility checks need from one page."""

    def __init__(self):
        super().__init__()
        self.h1 = 0
        self.ids = []
        self.label_for = set()
        self.controls = []
        self.images_without_alt = 0
        self.th_without_scope = 0
        self.buttons = []
        self._button = None
        self.html_lang = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "html":
            self.html_lang = attrs.get("lang")
        elif tag == "h1":
            self.h1 += 1
        elif tag == "label" and attrs.get("for"):
            self.label_for.add(attrs["for"])
        elif tag in LABELLED_TAGS and attrs.get("type", "text") not in UNLABELLED_TYPES:
            self.controls.append(attrs)
        elif tag == "img" and "alt" not in attrs:
            self.images_without_alt += 1
        elif tag == "th" and "scope" not in attrs:
            self.th_without_scope += 1
        elif tag == "button":
            self._button = {"aria-label": attrs.get("aria-label"), "text": ""}

    def handle_data(self, data):
        if self._button is not None:
            self._button["text"] += data

    def handle_endtag(self, tag):
        if tag == "button" and self._button is not None:
            self.buttons.append(self._button)
            self._button = None


class EveryPageTests(MatrixFixtures, TestCase):
    def pages(self):
        """Every (user, page) pair the matrix says returns 200."""
        clients = self.clients()
        for name, (args, expected) in self.matrix().items():
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, expected, strict=True):
                if outcome == 200:
                    yield user, name, clients[user].get(url)

    def test_security_headers_and_enforced_csp(self):
        count = 0
        for user, name, response in self.pages():
            with self.subTest(page=name, user=user):
                self.assertEqual(response["X-Frame-Options"], "DENY")
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                self.assertEqual(response["Referrer-Policy"], "same-origin")
                policy = response["Content-Security-Policy"]
                self.assertNotIn("Content-Security-Policy-Report-Only", response)
                self.assertNotIn("unsafe-inline", policy)
                nonce = re.search(r"'nonce-([^']+)'", policy).group(1)
                for tag in re.findall(r"<script\b[^>]*>", response.content.decode()):
                    self.assertIn(f'nonce="{nonce}"', tag)
                    self.assertIn("src=", tag)
                count += 1
        self.assertGreater(count, 60)

    def test_accessibility_basics(self):
        for user, name, response in self.pages():
            audit = PageAudit()
            audit.feed(response.content.decode())
            with self.subTest(page=name, user=user):
                self.assertEqual(audit.html_lang, "en")
                self.assertEqual(audit.h1, 1, "exactly one main heading")
                duplicates = {i for i in audit.ids if audit.ids.count(i) > 1}
                self.assertFalse(duplicates, f"duplicate ids {duplicates}")
                for control in audit.controls:
                    labelled = (
                        control.get("id") in audit.label_for
                        or control.get("aria-label")
                        or control.get("aria-labelledby")
                    )
                    self.assertTrue(labelled, f"unlabelled form control {control}")
                for button in audit.buttons:
                    self.assertTrue(button["text"].strip() or button["aria-label"], "button without text")
                self.assertEqual(audit.images_without_alt, 0)
                self.assertEqual(audit.th_without_scope, 0)
                self.assertIn('href="#main"', response.content.decode())

    def test_no_technical_details_leak(self):
        for user, name, response in self.pages():
            with self.subTest(page=name, user=user):
                body = response.content.decode()
                self.assertNotIn("Traceback", body)
                self.assertNotIn('csrfmiddlewaretoken" value=""', body)


class ErrorPageTests(TestCase):
    def assert_friendly(self, response, status, heading):
        self.assertEqual(response.status_code, status)
        body = response.content.decode()
        self.assertIn(heading, body)
        for leak in ("Traceback", "Exception", "settings", "DEBUG", "django."):
            self.assertNotIn(leak, body)

    def test_404(self):
        self.assert_friendly(self.client.get("/no-such-page/"), 404, "Page not found")
        self.assert_friendly(
            self.client.get(reverse("programs:detail", args=["missing"])), 404, "Page not found"
        )

    def test_403(self):
        from accounts.tests.helpers import make_user

        client = Client()
        client.force_login(make_user())
        self.assert_friendly(client.get(reverse("platform_admin:users")), 403, "Not allowed")

    def test_csrf_failure(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("accounts:login"), {"username": "a@example.com", "password": "x"})
        self.assert_friendly(response, 403, "Form expired")

    def test_400_and_500(self):
        request = RequestFactory().get("/")
        self.assert_friendly(defaults.bad_request(request, Exception("hidden detail")), 400, "Bad request")
        response = defaults.server_error(request)
        self.assert_friendly(response, 500, "Something went wrong")
        self.assertNotIn("hidden detail", response.content.decode())


class HelpTextLinkTests(MatrixFixtures, TestCase):
    """Every aria-describedby on a page points at an element that exists."""

    def test_described_by_targets_exist(self):
        clients = self.clients()
        pages = [
            (clients["visitor"], reverse("accounts:register")),
            (clients["owner_a"], reverse("programs:edit_rules", args=[self.w.program.slug])),
            (clients["owner_a"], reverse("reports:triage_detail", args=[self.report.reference])),
            (clients["alice"], reverse("reports:create", args=[self.w.other_program.slug])),
            (clients["admin"], reverse("platform_admin:user", args=[self.w.alice.pk])),
        ]
        for client, url in pages:
            html = client.get(url).content.decode()
            ids = set(re.findall(r'\sid="([^"]+)"', html))
            with self.subTest(url=url):
                targets = re.findall(r'aria-describedby="([^"]+)"', html)
                self.assertTrue(targets)
                for target in targets:
                    self.assertIn(target, ids)

    def test_help_text_set_after_form_creation_is_shown(self):
        from unittest import mock

        asset = self.w.program.assets.order_by("id").first()
        client = self.clients()["owner_a"]
        with mock.patch("programs.services.asset_is_referenced", return_value=True):
            html = client.get(
                reverse("programs:edit_asset", args=[self.w.program.slug, asset.pk])
            ).content.decode()
        self.assertEqual(html.count("Locked: a report uses this asset."), 2)
        self.assertIn('aria-describedby="id_identifier_helptext"', html)
        self.assertIn('id="id_identifier_helptext"', html)
