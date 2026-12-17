"""Content files: validation rules, the lock file and the journey_lock command (D5, C3)."""

import json
import shutil
from io import StringIO

from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

from journey.content import ContentError, build_lock, load_content, lock_problems

from .helpers import FIXTURE, copy_fixture, edit_json


class ContentTestCase(SimpleTestCase):
    def setUp(self):
        self.root = copy_fixture()
        self.addCleanup(shutil.rmtree, self.root, True)

    def problems(self):
        try:
            content = load_content(self.root)
        except ContentError as error:
            return error.problems
        return lock_problems(content)

    def assertProblem(self, fragment):
        problems = self.problems()
        self.assertTrue(any(fragment in p for p in problems), problems)

    def edit_case(self, change, name="scope/alpha"):
        chapter, slug = name.split("/")
        edit_json(self.root / "cases" / chapter / f"{slug}.json", change)


class ValidationTests(ContentTestCase):
    def test_fixture_is_valid_and_locked(self):
        content = load_content(FIXTURE)
        self.assertEqual(len(content.published_cases()), 3)
        self.assertEqual(lock_problems(content), [])

    def test_live_content_is_the_approved_set(self):
        """D5: the owner-approved 13 cases (37 questions) of chapters 1-3, plus
        chapter 4 (D10): 17 cases, 49 questions and 22 milestones, all locked."""
        content = load_content(settings.JOURNEY_CONTENT_DIR)
        self.assertEqual(lock_problems(content), [])
        cases = content.published_cases()
        self.assertEqual(len(cases), 17)
        first_three = [case for case in cases if case.chapter != "impact"]
        self.assertEqual(sum(len(case.questions) for case in first_three), 37)
        self.assertEqual(sum(len(case.questions) for case in cases), 49)
        self.assertEqual([c.key for c in content.chapters], ["scope", "report-craft", "disclosure", "impact"])
        self.assertEqual([len(c.published_cases) for c in content.chapters], [4, 5, 4, 4])
        self.assertEqual(len([m for m in content.milestones if m.kind == "stamp"]), 17)
        self.assertEqual(
            sorted(m.title for m in content.milestones if m.kind != "stamp"),
            ["Disclosure Steward", "Field Guide", "Report Crafter", "Scope Navigator", "Severity Calibrator"],
        )
        # The Field Guide seal keeps exactly its locked 13 cases.
        self.assertEqual(len(content.milestone("seal-field-guide").requires), 13)

    def test_impact_chapter_owner_corrections_are_present(self):
        """The owner's three final wording corrections to chapter 4."""
        content = load_content(settings.JOURNEY_CONTENT_DIR)

        def best(case, question):
            return next(o for o in content.case(case).question(question).options if o.correct)

        # 1. No categorical claim about personal data; the guide's classification decides.
        first = best("impact/when-the-program-disagrees", "first").explanation
        self.assertEqual(
            first,
            "The organisation's guide classifies these as public profile data. "
            "Its severity decision follows that classification.",
        )
        self.assertNotIn("aren't personal data", first)
        # 2. High as a starting point, own accounts only, limitation disclosed, organisation decides.
        level = best("impact/reading-the-guide", "level")
        self.assertIn("starting point", level.text)
        for phrase in ("only your own two accounts", "did not access any real passenger", "final severity"):
            self.assertIn(phrase, level.explanation)
        # 3. Reset-code attempts only on the researcher's own account, nothing more.
        evidence = best("impact/same-bug-different-impact", "evidence").text
        for phrase in ("Only against your own account", "takeover", "exhaust", "anyone else's account"):
            self.assertIn(phrase, evidence)

    def test_calibration_never_rewards_a_higher_rating_for_its_own_sake(self):
        """D10: in every Impact & Severity question, the best answer is never
        the highest-rated option, and every option is explained."""
        content = load_content(settings.JOURNEY_CONTENT_DIR)
        for case in [c for c in content.published_cases() if c.chapter == "impact"]:
            for question in case.questions:
                best = next(o for o in question.options if o.correct)
                with self.subTest(case=case.key, question=question.id):
                    self.assertNotIn("Critical", best.text.split(":")[0])
                    self.assertTrue(all(o.explanation for o in question.options))

    def test_owner_corrections_are_present(self):
        content = load_content(settings.JOURNEY_CONTENT_DIR)

        def best(case, question):
            return next(o for o in content.case(case).question(question).options if o.correct)

        # Correction 2: no further testing after real patient data has appeared.
        stop = best("scope/when-to-stop", "evidence")
        self.assertIn("Stop testing", stop.text)
        self.assertNotIn("test account", stop.text + stop.explanation)
        # Correction 3: severity from exploitability, realistic impact and program guidance.
        factors = best("report-craft/impact-in-plain-words", "factors").text
        for idea in ("exploited", "realistic impact", "severity guidance"):
            self.assertIn(idea, factors)
        # Correction 4: a database error is not automatically a vulnerability.
        ai = content.case("report-craft/ai-assisted-findings")
        self.assertIn("not automatically a vulnerability", best(ai.key, "error").explanation)
        self.assertTrue(best(ai.key, "generic-error").text.startswith("Not on its own"))

    def test_missing_folder_is_empty_content(self):
        self.assertTrue(load_content(self.root / "nothing-here").is_empty)

    def test_real_looking_hosts_are_refused(self):
        self.edit_case(lambda d: d.update(situation="Testing shop.realbank.com today."))
        self.assertProblem("looks like a real host")

    def test_html_and_links_are_refused(self):
        self.edit_case(lambda d: d.update(summary="<script>x</script>"))
        self.assertProblem("HTML is not allowed")
        self.edit_case(lambda d: d.update(summary="See https://app.test-org.example"))
        self.assertProblem("links are not allowed")

    def test_exactly_one_correct_option(self):
        def two_correct(d):
            d["questions"][0]["options"][1]["correct"] = True

        self.edit_case(two_correct)
        self.assertProblem("exactly one option must be correct (found 2)")

    def test_every_option_needs_an_explanation(self):
        def no_explanation(d):
            d["questions"][0]["options"][1]["explanation"] = " "

        self.edit_case(no_explanation)
        self.assertProblem("explanation: text is missing")

    def test_organisation_must_be_marked_fictional(self):
        self.edit_case(lambda d: d.update(organisation="Test Org"))
        self.assertProblem("(fictional)")

    def test_unknown_fields_are_refused(self):
        self.edit_case(lambda d: d.update(answer_log="x"))
        self.assertProblem("unknown field 'answer_log'")

    def test_milestone_must_require_known_case_and_version(self):
        def bad(d):
            d["milestones"][0]["requires"] = [{"case": "scope/alpha", "min_version": 2}]

        edit_json(self.root / "milestones.json", bad)
        self.assertProblem("min_version for scope/alpha must be between 1 and 1")

    def test_retired_milestone_needs_date(self):
        edit_json(self.root / "milestones.json", lambda d: d["milestones"][0].update(status="retired"))
        self.assertProblem("needs retired_on")


class LockTests(ContentTestCase):
    def test_changing_a_locked_version_is_refused(self):
        self.edit_case(lambda d: d.update(takeaway="A quietly changed takeaway."))
        self.assertProblem("changed after it was locked")

    def test_new_version_is_fine_once_locked(self):
        self.edit_case(lambda d: d.update(takeaway="Improved takeaway.", version=2))
        self.assertProblem("version 2 is not locked")
        call_command("journey_lock", content_dir=str(self.root), stdout=StringIO())
        self.assertEqual(self.problems(), [])
        lock = json.loads((self.root / "published.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(set(lock["cases"]["scope/alpha"]), {"1", "2"})  # version 1 stays recorded

    def test_locked_requirements_never_change(self):
        def widen(d):
            d["milestones"][3]["requires"] = d["milestones"][3]["requires"][:1]

        edit_json(self.root / "milestones.json", widen)
        self.assertProblem("requirements of milestone seal-scope changed")
        with self.assertRaises(CommandError):
            call_command("journey_lock", content_dir=str(self.root), stdout=StringIO())

    def test_locked_milestone_cannot_be_deleted(self):
        edit_json(self.root / "milestones.json", lambda d: d["milestones"].pop(0))
        self.assertProblem("Retire milestones instead of deleting them")

    def test_locked_case_cannot_be_deleted(self):
        (self.root / "cases" / "report-craft" / "gamma.json").unlink()
        edit_json(
            self.root / "milestones.json",
            lambda d: d.update(
                milestones=[
                    m for m in d["milestones"] if m["key"] in ("stamp-alpha", "stamp-beta", "seal-scope")
                ]
            ),
        )
        self.assertProblem("Locked case report-craft/gamma is missing")

    def test_retiring_a_milestone_keeps_requirements_valid(self):
        edit_json(
            self.root / "milestones.json",
            lambda d: d["milestones"][0].update(status="retired", retired_on="2026-12-01"),
        )
        self.assertEqual(self.problems(), [])

    def test_build_lock_is_stable(self):
        content = load_content(FIXTURE)
        self.assertEqual(build_lock(content), content.lock)

    def test_check_mode_writes_nothing(self):
        self.edit_case(lambda d: d.update(version=2, takeaway="New."))
        before = (self.root / "published.lock.json").read_text(encoding="utf-8")
        out = StringIO()
        call_command("journey_lock", content_dir=str(self.root), check=True, stdout=out)
        self.assertIn("Would lock 1 case version(s)", out.getvalue())
        self.assertEqual((self.root / "published.lock.json").read_text(encoding="utf-8"), before)
