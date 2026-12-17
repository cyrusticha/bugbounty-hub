"""Site-wide permission matrix (Revision 4 section 2.8, NFR-01, NFR-02).

Every named application URL is requested by six users: a visitor, Alice (a
researcher who wrote the report and draft used here), Bob (another
researcher), owner A (whose program it is), owner B (another organization)
and an administrator. Records outside a user's scope return 404, so their
existence is not revealed. A guard test fails if a new URL is added without
being classified here.

Codes: "login" = redirect to sign-in, "org" = redirect to create an
organization, "home"/"profile"/"platform"/"overview" = redirect there.
"""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from accounts.tests.helpers import PASSWORD
from programs import services as program_services
from programs.models import VulnerabilityCategory
from programs.tests.helpers import make_asset
from reports import services as report_services
from reports.tests.helpers import World, move, submitted_report

USERS = ("visitor", "alice", "bob", "owner_a", "owner_b", "admin")
REDIRECTS = {
    "login": None,  # filled per URL: sign-in with ?next=
    "org": "organizations:create",
    "home": "core:home",
    "profile": "accounts:profile",
    "platform": "dashboards:platform",
    "overview": "organizations:overview",
}
ADMIN_ONLY = ("login", 403, 403, 403, 403, 200)
OWNER_PAGE = ("login", "org", "org", 200, 404, 403)
OWNER_LIST = ("login", "org", "org", 200, 200, 403)
AUTHOR_ONLY = ("login", 200, 404, 404, 404, 404)
SIGNED_IN = ("login", 200, 200, 200, 200, 200)
PUBLIC = (200,) * 6
OFF = (404,) * 6  # features switched off by a setting


def url_names(resolver=None, namespace=""):
    resolver = resolver or get_resolver()
    found = []
    for pattern in resolver.url_patterns:
        if isinstance(pattern, URLResolver):
            prefix = f"{namespace}{pattern.namespace}:" if pattern.namespace else namespace
            found += url_names(pattern, prefix)
        elif isinstance(pattern, URLPattern) and pattern.name:
            found.append(namespace + pattern.name)
    return found


class MatrixFixtures:
    """Shared data and helpers: one published program with assets, Alice's
    submitted report and draft, and an open dispute by Bob."""

    @classmethod
    def setUpTestData(cls):
        w = World()
        cls.w = w
        cls.admin = get_user_model().objects.create_superuser(
            email="root@example.com", password=PASSWORD, display_name="Root"
        )
        cls.spare = make_asset(w.owner, w.program, identifier="spare.acme.example")
        cls.report = submitted_report(w.alice, w.program)
        cls.draft = report_services.create_draft(w.alice, w.program, {"title": "Alice draft"})
        rejected = move(w.owner, submitted_report(w.bob, w.program, title="Bob's"), "rejected", reason="No.")
        cls.dispute = report_services.open_dispute(w.bob, rejected, reason="Please.")
        cls.category = VulnerabilityCategory.objects.first()

    def matrix(self):
        w, slug = self.w, self.w.program.slug
        ref, asset = self.report.reference, self.spare.pk
        return {
            # Public pages
            "core:home": ((), PUBLIC),
            "programs:directory": ((), PUBLIC),
            "programs:detail": ((slug,), PUBLIC),
            "core:csp_report": ((), (405,) * 6),  # POST only, tested separately
            # Accounts
            "accounts:register": ((), (200, "home", "home", "home", "home", "home")),
            "accounts:login": ((), (200, "profile", "profile", "profile", "profile", "profile")),
            "accounts:logout": ((), (405,) * 6),  # POST only
            "accounts:profile": ((), SIGNED_IN),
            "accounts:password_change": ((), SIGNED_IN),
            # Dashboards
            "dashboards:researcher": ((), ("login", 200, 200, 200, 200, "platform")),
            "dashboards:platform": ((), ADMIN_ONLY),
            # Organizations
            "organizations:create": ((), ("login", 200, 200, "overview", "overview", 403)),
            "organizations:overview": ((), OWNER_LIST),
            "organizations:profile": ((), OWNER_LIST),
            # Program management (owner A's program)
            "programs:manage": ((), OWNER_LIST),
            "programs:create": ((), OWNER_LIST),
            "programs:edit_details": ((slug,), OWNER_PAGE),
            "programs:edit_rules": ((slug,), OWNER_PAGE),
            "programs:edit_scope": ((slug,), OWNER_PAGE),
            "programs:edit_rewards": ((slug,), OWNER_PAGE),
            "programs:edit_status": ((slug,), OWNER_PAGE),
            "programs:preview": ((slug,), OWNER_PAGE),
            "programs:delete": ((slug,), OWNER_PAGE),
            "programs:edit_asset": ((slug, asset), OWNER_PAGE),
            "programs:delete_asset": ((slug, asset), OWNER_PAGE),
            "programs:retire_asset": ((slug, asset), OWNER_PAGE),
            # Reports (Alice's)
            "reports:create": ((slug,), ("login", 200, 200, 403, 200, 403)),
            "reports:mine": ((), SIGNED_IN),
            "reports:detail": ((ref,), AUTHOR_ONLY),
            "reports:dispute": ((ref,), AUTHOR_ONLY),
            "reports:edit_draft": ((self.draft.pk,), AUTHOR_ONLY),
            "reports:delete_draft": ((self.draft.pk,), AUTHOR_ONLY),
            "reports:triage": ((), OWNER_LIST),
            "reports:triage_detail": ((ref,), OWNER_PAGE),
            # Administrator area
            "reports:admin_disputes": ((), ADMIN_ONLY),
            "reports:admin_dispute": ((self.dispute.pk,), ADMIN_ONLY),
            "platform_admin:users": ((), ADMIN_ONLY),
            "platform_admin:user": ((w.alice.pk,), ADMIN_ONLY),
            "platform_admin:organizations": ((), ADMIN_ONLY),
            "platform_admin:organization": ((w.org.pk,), ADMIN_ONLY),
            "platform_admin:programs": ((), ADMIN_ONLY),
            "platform_admin:program": ((w.program.pk,), ADMIN_ONLY),
            "platform_admin:reports": ((), ADMIN_ONLY),
            "platform_admin:report": ((ref,), ADMIN_ONLY),
            "platform_admin:audit": ((), ADMIN_ONLY),
            "platform_admin:categories": ((), ADMIN_ONLY),
            "platform_admin:category": ((self.category.pk,), ADMIN_ONLY),
            # Practice Journey: switched off by default (JOURNEY_ENABLED), so 404 for everyone.
            # Access rules while switched on are tested in journey/tests/test_views.py.
            "journey:home": ((), OFF),
            "journey:case": (("scope", "in-or-out"), OFF),
            "journey:writeup": (("order-receipts",), OFF),
            "journey:milestones": ((), OFF),
            "journey:settings": ((), OFF),
            "journey:reset": ((), OFF),
            "journey:admin_metrics": ((), OFF),
            # Feedback features: switched off by default (FEEDBACK_ENABLED), so 404 for everyone.
            # Access rules while switched on are tested in feedback/tests/test_acceptance.py.
            "feedback:notifications": ((), OFF),
            "feedback:outcomes": ((), OFF),
            "feedback:templates": ((), OFF),
            "feedback:template_create": ((), OFF),
            "feedback:template_edit": ((1,), OFF),
            "feedback:template_delete": ((1,), OFF),
            "feedback:thanks": ((ref,), OFF),
            "feedback:reminders": ((), OFF),
            # Phase 3 showcase and recognition: switched off by default (SHOWCASE_ENABLED), so 404
            # for everyone. Access rules while switched on are tested in showcase/tests/.
            "showcase:public": (("no-such-token",), OFF),
            "showcase:manage": ((), OFF),
            "showcase:preview": ((), OFF),
            "showcase:nominate": ((ref,), OFF),
            "showcase:admin": ((), OFF),
        }

    def clients(self):
        users = {
            "alice": self.w.alice,
            "bob": self.w.bob,
            "owner_a": self.w.owner,
            "owner_b": self.w.other_owner,
            "admin": self.admin,
        }
        result = {"visitor": Client()}
        for name, user in users.items():
            client = Client()
            client.force_login(user)
            result[name] = client
        return result

    def check(self, response, expected, url):
        if expected == "login":
            self.assertRedirects(
                response, f"{reverse('accounts:login')}?next={url}", fetch_redirect_response=False
            )
        elif isinstance(expected, str):
            self.assertRedirects(response, reverse(REDIRECTS[expected]), fetch_redirect_response=False)
        else:
            self.assertEqual(response.status_code, expected)


class PermissionMatrixTests(MatrixFixtures, TestCase):
    def test_every_url_is_classified(self):
        names = {name for name in url_names() if not name.startswith("admin:")}
        self.assertEqual(names, set(self.matrix()), "Classify every new URL in this matrix.")

    def test_get(self):
        clients = self.clients()
        for name, (args, expected) in self.matrix().items():
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, expected, strict=True):
                with self.subTest(url=name, user=user):
                    self.check(clients[user].get(url), outcome, url)

    def test_post_is_refused_wherever_get_is(self):
        """A user who may not open a page cannot change anything through it either."""
        skip = {"core:csp_report", "accounts:logout", "accounts:login", "accounts:register"}
        clients = self.clients()
        data = {"action": "suspend", "reason": "x", "form": "status", "new_status": "rejected", "title": "x"}
        for name, (args, expected) in self.matrix().items():
            if name in skip:
                continue
            url = reverse(name, args=args)
            for user, outcome in zip(USERS, expected, strict=True):
                if outcome == 200 or outcome in ("home", "profile", "platform", "overview"):
                    continue
                with self.subTest(url=name, user=user):
                    response = clients[user].post(url, data)
                    if outcome in (403, 404) and response.status_code == 405:
                        continue  # read-only page: 405 for every record, so nothing is revealed
                    self.check(response, outcome, url)
        self.w.alice.refresh_from_db()
        self.report.refresh_from_db()
        self.assertTrue(self.w.alice.is_active)
        self.assertEqual(self.report.status, "submitted")

    def test_unknown_records_are_404_not_500(self):
        admin, owner, alice = (self.clients()[k] for k in ("admin", "owner_a", "alice"))
        cases = [
            (alice, reverse("reports:detail", args=["BB-0000-00000"])),
            (alice, reverse("reports:edit_draft", args=[999999])),
            (owner, reverse("programs:edit_details", args=["no-such-program"])),
            (owner, reverse("reports:triage_detail", args=["BB-0000-00000"])),
            (admin, reverse("platform_admin:user", args=[999999])),
            (admin, reverse("reports:admin_dispute", args=[999999])),
            (alice, reverse("programs:detail", args=["no-such-program"])),
        ]
        for client, url in cases:
            with self.subTest(url=url):
                self.assertEqual(client.get(url).status_code, 404)

    def test_draft_programs_hidden_from_public(self):
        draft = program_services.create_program(self.w.owner, title="Secret", summary="s", description="d")
        for user, client in self.clients().items():
            with self.subTest(user=user):
                self.assertEqual(client.get(reverse("programs:detail", args=[draft.slug])).status_code, 404)
