"""Phase 3 write-up challenges (F26): reviewed, locked content; explained
feedback on five criteria; unlimited retries; the text is never stored."""

import json
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from journey import services, writeups
from journey.content import ContentError, clear_cache
from journey.models import JourneyProgress
from reports.tests.helpers import World

LIVE = settings.BASE_DIR / "journey" / "content"
MARKER = "UNIQUE-DRAFT-MARKER-7731"


def model_draft(writeup, marker=""):
    draft = dict(writeup.model)
    draft["summary"] = draft["summary"] + marker
    return draft


class ContentTests(TestCase):
    def setUp(self):
        writeups.clear_cache()
        self.addCleanup(writeups.clear_cache)

    def copy(self):
        target = Path(tempfile.mkdtemp(prefix="writeups-"))
        self.addCleanup(shutil.rmtree, target, ignore_errors=True)
        shutil.copytree(LIVE / "writeups", target, dirs_exist_ok=True)
        return target

    def edit(self, path, change):
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_live_writeups_are_valid_and_locked(self):
        found = writeups.load_writeups(LIVE / "writeups")
        self.assertGreaterEqual(len(found.published()), 3)
        self.assertEqual(writeups.lock_problems(found), [])

    def test_every_model_writeup_passes_its_own_checks(self):
        for writeup in writeups.load_writeups(LIVE / "writeups").published():
            with self.subTest(writeup=writeup.key):
                result = writeups.review(writeup, writeup.model)
                self.assertTrue(result.all_ok, [h.text for c in result.criteria for h in c.hints])

    def test_changing_a_locked_version_is_refused(self):
        root = self.copy()
        self.edit(root / "order-receipts.json", lambda d: d.update(title="Changed title"))
        problems = writeups.lock_problems(writeups.load_writeups(root))
        self.assertTrue(any("changed after it was locked" in p for p in problems))
        with self.assertRaises(ContentError):
            writeups.build_lock(writeups.load_writeups(root))

    def test_real_hosts_and_unfictional_organisations_are_refused(self):
        root = self.copy()
        self.edit(
            root / "order-receipts.json", lambda d: d.update(finding="Tested shop.realcompany.com today.")
        )
        self.edit(root / "reset-link-reuse.json", lambda d: d.update(organisation="Harbour Clinic"))
        with self.assertRaises(ContentError) as caught:
            writeups.load_writeups(root)
        text = " ".join(caught.exception.problems)
        self.assertIn("real host", text)
        self.assertIn("(fictional)", text)

    def test_attack_strings_in_model_answers_are_refused(self):
        root = self.copy()

        def change(data):
            data["model"]["evidence"] = "I sent ' OR 1=1 to the form."

        self.edit(root / "order-receipts.json", change)
        with self.assertRaises(ContentError):
            writeups.load_writeups(root)


class ReviewTests(TestCase):
    def setUp(self):
        writeups.clear_cache()
        self.writeup = writeups.load_writeups(LIVE / "writeups").get("order-receipts")

    def hints(self, draft):
        result = writeups.review(self.writeup, draft)
        return {c.key: [h.text for h in c.hints] for c in result.criteria}

    def test_empty_draft_fails_every_criterion(self):
        result = writeups.review(self.writeup, {})
        self.assertEqual(result.ok_count, 0)
        self.assertEqual([c.key for c in result.criteria], list(writeups.CRITERION_KEYS))

    def test_overstated_impact_gets_a_hint(self):
        draft = dict(self.writeup.model, impact=self.writeup.model["impact"] + " This affects all users.")
        self.assertTrue(any("worst case" in h for h in self.hints(draft)["impact"]))

    def test_unsafe_evidence_gets_a_hint(self):
        draft = dict(self.writeup.model, evidence=self.writeup.model["evidence"] + " password: hunter2")
        self.assertTrue(any("attack strings" in h for h in self.hints(draft)["evidence"]))

    def test_missing_asset_and_scope_get_hints(self):
        draft = dict(self.writeup.model, scope="The shop.")
        self.assertEqual(len(self.hints(draft)["scope"]), 2)

    def test_missing_limits_get_a_hint(self):
        draft = dict(self.writeup.model, impact="Customers can read receipts, names and addresses of others.")
        self.assertTrue(any("limit" in h for h in self.hints(draft)["impact"]))


class ReviewCorrectionTests(TestCase):
    """Owner review corrections (17 December 2026): equivalent scope wording,
    context-aware low-impact matching, and the W1 summary's honest limits."""

    def setUp(self):
        writeups.clear_cache()
        found = writeups.load_writeups(LIVE / "writeups")
        self.receipts = found.get("order-receipts")
        self.verbose = found.get("verbose-error-page")

    def criterion(self, writeup, draft, key):
        result = writeups.review(writeup, draft)
        return next(c for c in result.criteria if c.key == key)

    def scope_draft(self, scope):
        return dict(self.verbose.model, scope=scope)

    def test_equivalent_scope_wording_is_accepted(self):
        asset = self.verbose.asset
        for wording in (
            f"Asset: {asset}, which is covered by the program.",
            f"Asset: {asset}, listed in the program scope.",
            f"Asset: {asset}, an authorized target for this program.",
            f"Asset: {asset}, an authorised target for this program.",
            f"Asset: {asset}. It is in scope.",
            f"Asset: {asset}, within the scope of the program.",
        ):
            with self.subTest(wording=wording):
                self.assertTrue(self.criterion(self.verbose, self.scope_draft(wording), "scope").ok)

    def test_missing_scope_confirmation_is_still_flagged(self):
        scope = self.criterion(self.verbose, self.scope_draft(f"Asset: {self.verbose.asset}."), "scope")
        self.assertEqual([h.text for h in scope.hints], ["Confirm that the asset is in the program's scope."])
        missing_asset = self.criterion(
            self.verbose, self.scope_draft("The tracking site, covered by the program."), "scope"
        )
        self.assertFalse(missing_asset.ok)

    def impact(self, text):
        return self.criterion(self.verbose, dict(self.verbose.model, impact=text), "impact")

    def test_low_effort_alone_does_not_pass(self):
        result = self.impact(
            "The error page appears with low effort to exploit, for anyone who visits the site."
        )
        self.assertTrue(any("no direct harm" in h.text for h in result.hints))

    def test_low_impact_wording_passes(self):
        for text in (
            "This is low impact: it reveals the framework version and an internal path to visitors.",
            "This is a low-severity information disclosure that reveals the framework version.",
            "The impact is low: visitors can learn the framework version and an internal path.",
            "This is informational: visitors can learn the framework version and an internal path.",
            "On its own this reveals the framework version; I found nothing further to do with it.",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.impact(text).ok, [h.text for h in self.impact(text).hints])

    def test_w1_model_summary_separates_demonstrated_from_potential(self):
        summary = self.receipts.model["summary"]
        self.assertIn("my own test accounts", summary)
        self.assertIn("did not test real customers", summary)
        self.assertIn("may expose", summary)
        self.assertEqual(self.receipts.version, 2)
        self.assertEqual(self.verbose.version, 2)

    def test_earlier_versions_stay_in_the_lock(self):
        lock = writeups.load_writeups(LIVE / "writeups").lock
        for key in ("order-receipts", "verbose-error-page"):
            self.assertEqual(set(lock[key]), {"1", "2"})
        self.assertEqual(set(lock["reset-link-reuse"]), {"1"})


class ViewTests(TestCase):
    def setUp(self):
        self._flags = override_settings(JOURNEY_ENABLED=True, JOURNEY_CONTENT_DIR=LIVE)
        self._flags.enable()
        self.addCleanup(self._flags.disable)
        for clear in (clear_cache, writeups.clear_cache):
            clear()
            self.addCleanup(clear)
        cache.clear()
        self.w = World()
        self.alice = self.w.alice
        self.writeup = writeups.get_writeups().get("order-receipts")
        self.url = reverse("journey:writeup", args=["order-receipts"])

    def test_listed_on_the_map(self):
        self.client.force_login(self.alice)
        page = self.client.get(reverse("journey:home")).content.decode()
        self.assertIn("Write-up challenges", page)
        self.assertIn(self.url, page)

    def test_incomplete_draft_shows_feedback_and_is_not_completed(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url, {"summary": "Bug."})
        self.assertContains(response, "worth another look")
        self.assertContains(response, "Model write-up")
        row = JourneyProgress.objects.get(user=self.alice, case_key="writeup/order-receipts")
        self.assertIsNone(row.completed_at)
        self.assertEqual(row.answer_checks, 1)

    def test_good_draft_completes_and_text_is_never_stored(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url, model_draft(self.writeup, MARKER))
        self.assertContains(response, "Write-up complete")
        row = JourneyProgress.objects.get(user=self.alice, case_key="writeup/order-receipts")
        self.assertIsNotNone(row.completed_at)
        self.assertNotIn(MARKER, json.dumps(list(JourneyProgress.objects.values()), default=str))
        self.assertNotIn(MARKER, json.dumps(list(AuditLog.objects.values()), default=str))
        again = self.client.get(self.url).content.decode()
        self.assertNotIn(MARKER, again)
        self.assertIn("Completed", again)

    def test_completion_shows_in_history_but_not_in_case_totals(self):
        before = services.overview(self.alice).done
        services.check_writeup(self.alice, self.writeup, self.writeup.model)
        self.assertEqual(services.overview(self.alice).done, before)
        self.assertTrue(any(kind == "writeup" for _, kind, _ in services.history(self.alice)))

    def test_retries_are_unlimited_at_human_speed(self):
        self.client.force_login(self.alice)
        for _ in range(5):
            self.assertEqual(self.client.post(self.url, {"summary": "x"}).status_code, 200)

    @override_settings(JOURNEY_CHECK_LIMIT=1)
    def test_flooding_is_throttled(self):
        self.client.force_login(self.alice)
        self.client.post(self.url, {"summary": "x"})
        self.assertEqual(self.client.post(self.url, {"summary": "x"}).status_code, 429)

    def test_access_rules(self):
        from django.contrib.auth import get_user_model

        self.assertEqual(self.client.get(self.url).status_code, 302)
        admin = get_user_model().objects.create_superuser(
            email="root@example.com", password="x-Strong-Pass-123", display_name="Root"
        )
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse("journey:writeup", args=["no-such"])).status_code, 404)
        services.set_preferences(self.alice, hidden=True, celebration="full")
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_overlong_sections_are_refused(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url, {"summary": "x" * (writeups.MAX_SECTION + 1)})
        self.assertContains(response, "Ensure this value has at most")
        self.assertFalse(JourneyProgress.objects.filter(user=self.alice).exists())


@override_settings(JOURNEY_ENABLED=False)
class SwitchedOffTests(TestCase):
    def test_404_when_off(self):
        self.client.force_login(World().alice)
        self.assertEqual(
            self.client.get(reverse("journey:writeup", args=["order-receipts"])).status_code, 404
        )
