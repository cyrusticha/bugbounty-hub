"""Practice content: read from reviewed files, validated, cached in memory.

Layout of settings.JOURNEY_CONTENT_DIR:

    chapters.json                 the chapters, in order
    cases/<chapter>/<case>.json   one file per practice case (key, version, questions)
    milestones.json               stamps, chapter seals and the final seal
    published.lock.json           fingerprints of published case versions and the
                                  locked requirements of every milestone (C3)

Nothing here touches the database. A content mistake is reported by the
system check (journey.checks) and by the tests, never silently skipped.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from django.conf import settings

KEY_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
CASE_KEY_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*$")
HTML_RE = re.compile(r"<\s*/?\s*[a-zA-Z!]")
URL_SCHEME_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://")
HOST_RE = re.compile(r"\b(?:[a-z0-9-]+\.)+([a-z]{2,})\b", re.IGNORECASE)
ALLOWED_TLDS = {"example", "test", "invalid"}

MILESTONE_KINDS = ("stamp", "seal", "final")
STATUSES = ("published", "retired")

CASE_FIELDS = {
    "key",
    "chapter",
    "order",
    "version",
    "status",
    "title",
    "summary",
    "organisation",
    "brief",
    "situation",
    "questions",
    "takeaway",
}
BRIEF_FIELDS = {"program", "in_scope", "out_of_scope", "rules"}
QUESTION_FIELDS = {"id", "prompt", "options"}
OPTION_FIELDS = {"id", "text", "correct", "explanation"}
CHAPTER_FIELDS = {"key", "order", "title", "story_title", "summary", "art"}
MILESTONE_FIELDS = {
    "key",
    "kind",
    "chapter",
    "title",
    "description",
    "art",
    "requires",
    "status",
    "retired_on",
}


class ContentError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class Option:
    id: str
    text: str
    correct: bool
    explanation: str


@dataclass(frozen=True)
class Question:
    id: str
    prompt: str
    options: tuple

    def option(self, option_id):
        return next((option for option in self.options if option.id == option_id), None)


@dataclass(frozen=True)
class Case:
    key: str
    chapter: str
    order: int
    version: int
    status: str
    title: str
    summary: str
    organisation: str
    program: str
    in_scope: tuple
    out_of_scope: tuple
    rules: tuple
    situation: str
    questions: tuple
    takeaway: str
    fingerprint: str

    @property
    def slug(self):
        return self.key.split("/", 1)[1]

    @property
    def is_published(self):
        return self.status == "published"

    def question(self, question_id):
        return next((question for question in self.questions if question.id == question_id), None)


@dataclass(frozen=True)
class Chapter:
    key: str
    order: int
    title: str
    story_title: str
    summary: str
    art: str
    cases: tuple = ()

    @property
    def published_cases(self):
        return tuple(case for case in self.cases if case.is_published)


@dataclass(frozen=True)
class Requirement:
    case: str
    min_version: int


@dataclass(frozen=True)
class Milestone:
    key: str
    kind: str
    chapter: str
    title: str
    description: str
    art: str
    requires: tuple
    status: str
    retired_on: date | None

    @property
    def is_retired(self):
        return self.status == "retired"


@dataclass(frozen=True)
class Content:
    chapters: tuple = ()
    milestones: tuple = ()
    cases_by_key: dict = field(default_factory=dict)
    milestones_by_key: dict = field(default_factory=dict)
    lock: dict = field(default_factory=dict)

    @property
    def is_empty(self):
        return not self.chapters

    def case(self, key):
        return self.cases_by_key.get(key)

    def milestone(self, key):
        return self.milestones_by_key.get(key)

    def published_cases(self):
        return [case for chapter in self.chapters for case in chapter.published_cases]


# --- fingerprints and the lock file -------------------------------------------


def fingerprint(raw_case):
    """A stable fingerprint of one case version's full content."""
    canonical = json.dumps(raw_case, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def requirement_list(milestone):
    return [{"case": r.case, "min_version": r.min_version} for r in milestone.requires]


def lock_problems(content):
    """Differences between the content and its lock file (condition C3).

    * every case's current version must be locked with the same fingerprint;
    * a locked version must never change: a change needs a new version number;
    * every locked milestone must still exist with exactly the locked requirements;
    * every milestone in the content must be locked.
    """
    problems = []
    locked_cases = content.lock.get("cases", {})
    locked_milestones = content.lock.get("milestones", {})
    for case in content.cases_by_key.values():
        versions = locked_cases.get(case.key, {})
        locked = versions.get(str(case.version))
        if locked is None:
            problems.append(
                f"Case {case.key} version {case.version} is not locked. Review it, then run journey_lock."
            )
        elif locked != case.fingerprint:
            problems.append(
                f"Case {case.key} version {case.version} changed after it was locked. "
                "Published versions never change: give the case a new version number."
            )
        older = [int(v) for v in versions if int(v) > case.version]
        if older:
            problems.append(f"Case {case.key} has a lower version than one already locked.")
    for key in locked_cases:
        if key not in content.cases_by_key:
            problems.append(f"Locked case {key} is missing. Retire cases instead of deleting them.")
    for key, locked in locked_milestones.items():
        milestone = content.milestone(key)
        if milestone is None:
            problems.append(f"Locked milestone {key} is missing. Retire milestones instead of deleting them.")
        elif requirement_list(milestone) != locked.get("requires"):
            problems.append(
                f"The requirements of milestone {key} changed after it was locked. "
                "Requirements never change: create a new milestone key instead."
            )
    for milestone in content.milestones:
        if milestone.key not in locked_milestones:
            problems.append(f"Milestone {milestone.key} is not locked. Review it, then run journey_lock.")
    return problems


def build_lock(content):
    """The lock file content after adding the current content. Refuses (raises
    ContentError) when that would change something already locked."""
    problems = [p for p in lock_problems(content) if "not locked" not in p]
    if problems:
        raise ContentError(problems)
    lock = {
        "cases": {key: dict(versions) for key, versions in content.lock.get("cases", {}).items()},
        "milestones": {key: dict(value) for key, value in content.lock.get("milestones", {}).items()},
    }
    for case in content.cases_by_key.values():
        lock["cases"].setdefault(case.key, {})[str(case.version)] = case.fingerprint
    for milestone in content.milestones:
        lock["milestones"].setdefault(milestone.key, {"requires": requirement_list(milestone)})
    lock["cases"] = {
        k: dict(sorted(v.items(), key=lambda item: int(item[0]))) for k, v in sorted(lock["cases"].items())
    }
    lock["milestones"] = dict(sorted(lock["milestones"].items()))
    return lock


# --- validation helpers -------------------------------------------------------


def _text_problems(where, value):
    problems = []
    if not isinstance(value, str) or not value.strip():
        return [f"{where}: text is missing."]
    if HTML_RE.search(value):
        problems.append(f"{where}: HTML is not allowed.")
    if URL_SCHEME_RE.search(value):
        problems.append(f"{where}: links are not allowed.")
    for match in HOST_RE.finditer(value):
        if match.group(1).lower() not in ALLOWED_TLDS:
            problems.append(
                f"{where}: '{match.group(0)}' looks like a real host; use the reserved .example domain."
            )
    return problems


def _fields_problems(where, data, allowed, required=None):
    if not isinstance(data, dict):
        return [f"{where}: expected an object."]
    problems = [f"{where}: unknown field '{name}'." for name in sorted(set(data) - allowed)]
    problems += [f"{where}: missing field '{name}'." for name in sorted((required or allowed) - set(data))]
    return problems


def _text_list(where, values, allow_empty=False):
    if not isinstance(values, list) or (not values and not allow_empty):
        return [f"{where}: expected a list of text."]
    problems = []
    for index, value in enumerate(values):
        problems += _text_problems(f"{where}[{index}]", value)
    return problems


def _read_json(path, problems):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        problems.append(f"{path.name}: cannot be read ({error.__class__.__name__}).")
        return None


def _parse_case(path, raw, chapters, problems):
    where = f"case file {path.parent.name}/{path.name}"
    found = _fields_problems(where, raw, CASE_FIELDS)
    if found:
        problems += found
        return None
    key = raw["key"]
    if not isinstance(key, str) or not CASE_KEY_RE.match(key):
        problems.append(f"{where}: key must look like 'chapter/case-name'.")
        return None
    where = f"case {key}"
    chapter_key, slug = key.split("/", 1)
    if raw["chapter"] != chapter_key or chapter_key not in chapters:
        problems.append(f"{where}: chapter must be '{chapter_key}' and must exist in chapters.json.")
    if path.parent.name != chapter_key or path.stem != slug:
        problems.append(f"{where}: file must be cases/{chapter_key}/{slug}.json.")
    if not isinstance(raw["version"], int) or isinstance(raw["version"], bool) or raw["version"] < 1:
        problems.append(f"{where}: version must be a whole number from 1.")
    if not isinstance(raw["order"], int) or isinstance(raw["order"], bool):
        problems.append(f"{where}: order must be a whole number.")
    if raw["status"] not in STATUSES:
        problems.append(f"{where}: status must be published or retired.")
    for name in ("title", "summary", "organisation", "situation", "takeaway"):
        problems += _text_problems(f"{where} {name}", raw[name])
    if isinstance(raw["organisation"], str) and "(fictional)" not in raw["organisation"]:
        problems.append(f"{where}: the organisation name must say '(fictional)'.")
    brief = raw["brief"]
    found = _fields_problems(f"{where} brief", brief, BRIEF_FIELDS)
    if found:
        problems += found
        brief = {"program": "", "in_scope": [], "out_of_scope": [], "rules": []}
    else:
        problems += _text_problems(f"{where} brief.program", brief["program"])
        problems += _text_list(f"{where} brief.in_scope", brief["in_scope"])
        problems += _text_list(f"{where} brief.out_of_scope", brief["out_of_scope"], allow_empty=True)
        problems += _text_list(f"{where} brief.rules", brief["rules"])
    questions = []
    if not isinstance(raw["questions"], list) or not raw["questions"]:
        problems.append(f"{where}: needs at least one question.")
    else:
        seen = set()
        for index, raw_question in enumerate(raw["questions"]):
            question = _parse_question(f"{where} question {index + 1}", raw_question, problems)
            if question is None:
                continue
            if question.id in seen:
                problems.append(f"{where}: question id '{question.id}' is used twice.")
            seen.add(question.id)
            questions.append(question)
    return Case(
        key=key,
        chapter=chapter_key,
        order=raw["order"] if isinstance(raw["order"], int) else 0,
        version=raw["version"] if isinstance(raw["version"], int) else 0,
        status=raw["status"],
        title=raw["title"],
        summary=raw["summary"],
        organisation=raw["organisation"],
        program=brief.get("program", ""),
        in_scope=tuple(brief.get("in_scope", [])),
        out_of_scope=tuple(brief.get("out_of_scope", [])),
        rules=tuple(brief.get("rules", [])),
        situation=raw["situation"],
        questions=tuple(questions),
        takeaway=raw["takeaway"],
        fingerprint=fingerprint(raw),
    )


def _parse_question(where, raw, problems):
    found = _fields_problems(where, raw, QUESTION_FIELDS)
    if found:
        problems += found
        return None
    if not isinstance(raw["id"], str) or not KEY_RE.match(raw["id"]):
        problems.append(f"{where}: id must be lowercase letters, digits and dashes.")
    problems += _text_problems(f"{where} prompt", raw["prompt"])
    options = []
    if not isinstance(raw["options"], list) or len(raw["options"]) < 2:
        problems.append(f"{where}: needs at least two options.")
        return None
    seen = set()
    for index, raw_option in enumerate(raw["options"]):
        option_where = f"{where} option {index + 1}"
        found = _fields_problems(option_where, raw_option, OPTION_FIELDS)
        if found:
            problems += found
            continue
        if not isinstance(raw_option["id"], str) or not KEY_RE.match(raw_option["id"]):
            problems.append(f"{option_where}: id must be lowercase letters, digits and dashes.")
        if raw_option["id"] in seen:
            problems.append(f"{where}: option id '{raw_option['id']}' is used twice.")
        seen.add(raw_option["id"])
        if not isinstance(raw_option["correct"], bool):
            problems.append(f"{option_where}: correct must be true or false.")
        problems += _text_problems(f"{option_where} text", raw_option["text"])
        problems += _text_problems(f"{option_where} explanation", raw_option["explanation"])
        options.append(
            Option(
                raw_option["id"], raw_option["text"], raw_option["correct"] is True, raw_option["explanation"]
            )
        )
    correct = sum(1 for option in options if option.correct)
    if correct != 1:
        problems.append(f"{where}: exactly one option must be correct (found {correct}).")
    return Question(raw["id"], raw["prompt"], tuple(options))


def _parse_milestone(raw, cases, chapters, problems):
    where = "milestone"
    found = _fields_problems(where, raw, MILESTONE_FIELDS)
    if found:
        problems += found
        return None
    key = raw["key"]
    if not isinstance(key, str) or not KEY_RE.match(key):
        problems.append(f"{where}: key must be lowercase letters, digits and dashes.")
        return None
    where = f"milestone {key}"
    if raw["kind"] not in MILESTONE_KINDS:
        problems.append(f"{where}: kind must be stamp, seal or final.")
    if raw["chapter"] is not None and raw["chapter"] not in chapters:
        problems.append(f"{where}: unknown chapter '{raw['chapter']}'.")
    if raw["status"] not in STATUSES:
        problems.append(f"{where}: status must be published or retired.")
    if not isinstance(raw["art"], str) or not KEY_RE.match(raw["art"]):
        problems.append(f"{where}: art must be an image name such as 'stamp-scope'.")
    problems += _text_problems(f"{where} title", raw["title"])
    problems += _text_problems(f"{where} description", raw["description"])
    retired_on = None
    if raw["status"] == "retired":
        try:
            retired_on = date.fromisoformat(raw["retired_on"])
        except TypeError, ValueError:
            problems.append(f"{where}: a retired milestone needs retired_on as YYYY-MM-DD.")
    elif raw["retired_on"] is not None:
        problems.append(f"{where}: retired_on must be null unless the milestone is retired.")
    requires = []
    if not isinstance(raw["requires"], list) or not raw["requires"]:
        problems.append(f"{where}: requires must list at least one case.")
    else:
        for item in raw["requires"]:
            if not isinstance(item, dict) or set(item) != {"case", "min_version"}:
                problems.append(f"{where}: each requirement needs exactly 'case' and 'min_version'.")
                continue
            case = cases.get(item["case"])
            if case is None:
                problems.append(f"{where}: requires unknown case '{item['case']}'.")
                continue
            if (
                not isinstance(item["min_version"], int)
                or isinstance(item["min_version"], bool)
                or not 1 <= item["min_version"] <= case.version
            ):
                problems.append(f"{where}: min_version for {case.key} must be between 1 and {case.version}.")
                continue
            requires.append(Requirement(item["case"], item["min_version"]))
        if len({r.case for r in requires}) != len(requires):
            problems.append(f"{where}: a case is required twice.")
    return Milestone(
        key=key,
        kind=raw["kind"],
        chapter=raw["chapter"],
        title=raw["title"],
        description=raw["description"],
        art=raw["art"],
        requires=tuple(requires),
        status=raw["status"],
        retired_on=retired_on,
    )


def load_content(directory):
    """Read and validate a content folder. Returns Content (empty when the
    folder has no chapters.json); raises ContentError listing every problem."""
    root = Path(directory)
    chapters_file = root / "chapters.json"
    if not chapters_file.exists():
        return Content()
    problems = []
    raw_chapters = _read_json(chapters_file, problems)
    chapter_meta = {}
    if raw_chapters is not None:
        if (
            not isinstance(raw_chapters, dict)
            or set(raw_chapters) != {"chapters"}
            or not isinstance(raw_chapters["chapters"], list)
        ):
            problems.append('chapters.json: expected {"chapters": [...]}.')
        else:
            for raw in raw_chapters["chapters"]:
                found = _fields_problems("chapter", raw, CHAPTER_FIELDS)
                if found:
                    problems += found
                    continue
                if not isinstance(raw["key"], str) or not KEY_RE.match(raw["key"]):
                    problems.append("chapter: key must be lowercase letters, digits and dashes.")
                    continue
                if raw["key"] in chapter_meta:
                    problems.append(f"chapter {raw['key']}: key used twice.")
                for name in ("title", "story_title", "summary"):
                    problems += _text_problems(f"chapter {raw['key']} {name}", raw[name])
                if not isinstance(raw["art"], str) or not KEY_RE.match(raw["art"]):
                    problems.append(f"chapter {raw['key']}: art must be an image name.")
                chapter_meta[raw["key"]] = raw

    cases = {}
    for path in sorted((root / "cases").glob("*/*.json")):
        raw = _read_json(path, problems)
        if raw is None:
            continue
        case = _parse_case(path, raw, chapter_meta, problems)
        if case is None:
            continue
        if case.key in cases:
            problems.append(f"case {case.key}: defined twice.")
        cases[case.key] = case

    milestones = []
    raw_milestones = (
        _read_json(root / "milestones.json", problems)
        if (root / "milestones.json").exists()
        else {"milestones": []}
    )
    if raw_milestones is not None:
        if (
            not isinstance(raw_milestones, dict)
            or set(raw_milestones) != {"milestones"}
            or not isinstance(raw_milestones["milestones"], list)
        ):
            problems.append('milestones.json: expected {"milestones": [...]}.')
        else:
            seen = set()
            for raw in raw_milestones["milestones"]:
                milestone = _parse_milestone(raw, cases, chapter_meta, problems)
                if milestone is None:
                    continue
                if milestone.key in seen:
                    problems.append(f"milestone {milestone.key}: key used twice.")
                seen.add(milestone.key)
                milestones.append(milestone)

    lock = {"cases": {}, "milestones": {}}
    lock_file = root / "published.lock.json"
    if lock_file.exists():
        raw_lock = _read_json(lock_file, problems)
        if isinstance(raw_lock, dict) and set(raw_lock) == {"cases", "milestones"}:
            lock = raw_lock
        elif raw_lock is not None:
            problems.append('published.lock.json: expected {"cases": {...}, "milestones": {...}}.')

    if problems:
        raise ContentError(problems)

    chapters = []
    for meta in sorted(chapter_meta.values(), key=lambda c: (c["order"], c["key"])):
        chapter_cases = tuple(
            sorted((c for c in cases.values() if c.chapter == meta["key"]), key=lambda c: (c.order, c.key))
        )
        chapters.append(
            Chapter(
                meta["key"],
                meta["order"],
                meta["title"],
                meta["story_title"],
                meta["summary"],
                meta["art"],
                chapter_cases,
            )
        )
    return Content(
        chapters=tuple(chapters),
        milestones=tuple(milestones),
        cases_by_key=cases,
        milestones_by_key={m.key: m for m in milestones},
        lock=lock,
    )


@lru_cache(maxsize=4)
def _cached(directory):
    return load_content(directory)


def get_content():
    """The validated content for settings.JOURNEY_CONTENT_DIR, read once per
    process. Raises ContentError if the files are invalid."""
    return _cached(str(settings.JOURNEY_CONTENT_DIR))


def clear_cache():
    _cached.cache_clear()
