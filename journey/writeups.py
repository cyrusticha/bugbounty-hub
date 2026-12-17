"""Write-up challenges (feature F26, Phase 3).

A researcher reads a fictional finding and writes the report: six short
sections. Automatic checks give explained hints on five criteria (clarity,
evidence quality, impact explanation, scope awareness, remediation
guidance). Retries are unlimited. Afterwards a model write-up and a
self-check rubric are shown.

Rules:

* Content is reviewed and lives in files (journey/content/writeups/), with
  its own lock: a published version never changes (as for cases, C1/C3).
* Fictional organisations under the reserved .example domain only; no live
  testing and no exploit payloads (checked like case content).
* The text a researcher writes is never stored, logged or shown to anyone
  else (condition C4). Only completion is recorded, in JourneyProgress,
  under the key "writeup/<key>".
* The checks reward honest, limited impact claims and never severity.
"""

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from django.conf import settings

from .content import ContentError, _fields_problems, _read_json, _text_list, _text_problems, fingerprint

KEY_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PROGRESS_PREFIX = "writeup/"
LOCK_NAME = "published.lock.json"
MAX_SECTION = 2000

SECTIONS = (
    ("summary", "Summary", "One or two sentences: what is wrong, where, and why it matters."),
    ("scope", "Asset and scope", "The exact asset affected, and that it is in the program's scope."),
    ("steps", "Steps to reproduce", "Numbered steps someone else can follow, using your own test accounts."),
    ("evidence", "Evidence", "The minimum evidence you collected: what you observed, nothing more."),
    ("impact", "Impact", "What you demonstrated, who could be affected, and what you did not test."),
    ("remediation", "Suggested remediation", "A practical fix the organisation could consider."),
)
SECTION_KEYS = tuple(key for key, _, _ in SECTIONS)
CRITERIA = (
    ("clarity", "Clarity"),
    ("evidence", "Evidence quality"),
    ("impact", "Impact explanation"),
    ("scope", "Scope awareness"),
    ("remediation", "Remediation guidance"),
)
CRITERION_KEYS = tuple(key for key, _ in CRITERIA)

RUBRIC = (
    "Could someone who has never seen this application follow your steps exactly?",
    "Is every claim under Impact something you actually showed, with its limits stated?",
    "Did you stay within scope and use only your own test accounts?",
    "Is your evidence the minimum needed, with no attack strings, secrets or other people's data?",
    "Is the suggested fix practical and specific to the problem?",
    "Would the organisation be able to decide severity themselves from what you wrote?",
)

WRITEUP_FIELDS = {
    "key",
    "version",
    "order",
    "status",
    "title",
    "summary",
    "organisation",
    "brief",
    "asset",
    "finding",
    "checks",
    "model",
    "takeaway",
}
BRIEF_FIELDS = {"program", "in_scope", "out_of_scope", "rules"}
CHECK_FIELDS = {"criterion", "section", "any", "hint", "why"}

# Generic wording that overstates impact. A hint, never a penalty: the
# researcher can always explain, but should describe what they showed.
OVERSTATEMENT = (
    "all users",
    "every user",
    "all customers",
    "every customer",
    "all patients",
    "every patient",
    "full account takeover",
    "complete compromise",
    "full compromise",
    "entire database",
    "catastrophic",
    "millions of",
)
# Evidence should never contain attack strings, secrets or passwords.
UNSAFE_EVIDENCE = re.compile(
    r"<\s*script|\bunion\s+select\b|\bor\s+1\s*=\s*1\b|\.\./\.\./|\bpassword\s*[:=]",
    re.IGNORECASE,
)
STEP_LINE = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+\S", re.MULTILINE)
# Ways of confirming scope. Matched as phrases, so they read the same in any
# sentence ("listed in the program scope", "an authorized target", ...).
IN_SCOPE_WORDS = (
    "in scope",
    "in-scope",
    "within scope",
    "within the scope",
    "program scope",
    "program's scope",
    "covered by the program",
    "covered by the bug bounty program",
    "authorized target",
    "authorised target",
)


@dataclass(frozen=True)
class Check:
    criterion: str
    section: str
    any: tuple
    hint: str
    why: str


@dataclass(frozen=True)
class Writeup:
    key: str
    version: int
    order: int
    status: str
    title: str
    summary: str
    organisation: str
    program: str
    in_scope: tuple
    out_of_scope: tuple
    rules: tuple
    asset: str
    finding: str
    checks: tuple
    model: dict
    takeaway: str
    fingerprint: str

    @property
    def is_published(self):
        return self.status == "published"

    @property
    def progress_key(self):
        return PROGRESS_PREFIX + self.key

    def model_sections(self):
        return [(label, self.model.get(key, "")) for key, label, _ in SECTIONS]


@dataclass(frozen=True)
class WriteupSet:
    writeups: tuple = ()
    lock: dict = field(default_factory=dict)

    def get(self, key):
        return next((w for w in self.writeups if w.key == key), None)

    def published(self):
        return [w for w in self.writeups if w.is_published]


def _parse(path, raw, problems):
    where = f"write-up file {path.name}"
    found = _fields_problems(where, raw, WRITEUP_FIELDS)
    if found:
        problems += found
        return None
    key = raw["key"]
    if not isinstance(key, str) or not KEY_RE.match(key) or path.stem != key:
        problems.append(f"{where}: key must be lowercase-with-dashes and match the file name.")
        return None
    where = f"write-up {key}"
    if not isinstance(raw["version"], int) or isinstance(raw["version"], bool) or raw["version"] < 1:
        problems.append(f"{where}: version must be a whole number from 1.")
    if not isinstance(raw["order"], int) or isinstance(raw["order"], bool):
        problems.append(f"{where}: order must be a whole number.")
    if raw["status"] not in ("published", "retired"):
        problems.append(f"{where}: status must be published or retired.")
    for name in ("title", "summary", "organisation", "asset", "finding", "takeaway"):
        problems += _text_problems(f"{where} {name}", raw[name])
    if isinstance(raw["organisation"], str) and "(fictional)" not in raw["organisation"]:
        problems.append(f"{where}: the organisation name must say '(fictional)'.")
    if isinstance(raw["asset"], str) and not raw["asset"].lower().endswith(".example"):
        problems.append(f"{where}: the asset must be a host under the reserved .example domain.")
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
        if isinstance(raw["asset"], str) and raw["asset"] not in brief["in_scope"]:
            problems.append(f"{where}: the asset must be listed in brief.in_scope.")
    model = raw["model"]
    if not isinstance(model, dict) or set(model) != set(SECTION_KEYS):
        problems.append(f"{where}: model needs exactly these sections: {', '.join(SECTION_KEYS)}.")
        model = {}
    else:
        for name in SECTION_KEYS:
            problems += _text_problems(f"{where} model.{name}", model[name])
            if isinstance(model[name], str) and UNSAFE_EVIDENCE.search(model[name]):
                problems.append(f"{where} model.{name}: no attack strings or secrets in content.")
    checks = []
    if not isinstance(raw["checks"], list) or not raw["checks"]:
        problems.append(f"{where}: needs at least one check.")
    else:
        for index, item in enumerate(raw["checks"]):
            spot = f"{where} check {index + 1}"
            found = _fields_problems(spot, item, CHECK_FIELDS)
            if found:
                problems += found
                continue
            if item["criterion"] not in CRITERION_KEYS:
                problems.append(f"{spot}: criterion must be one of {', '.join(CRITERION_KEYS)}.")
            if item["section"] not in SECTION_KEYS:
                problems.append(f"{spot}: section must be one of {', '.join(SECTION_KEYS)}.")
            words = item["any"]
            if (
                not isinstance(words, list)
                or not words
                or not all(isinstance(w, str) and w.strip() for w in words)
            ):
                problems.append(f"{spot}: 'any' must be a list of words or phrases.")
                words = []
            problems += _text_problems(f"{spot} hint", item["hint"])
            problems += _text_problems(f"{spot} why", item["why"])
            checks.append(
                Check(
                    item["criterion"],
                    item["section"],
                    tuple(w.lower() for w in words),
                    item["hint"],
                    item["why"],
                )
            )
    return Writeup(
        key=key,
        version=raw["version"] if isinstance(raw["version"], int) else 0,
        order=raw["order"] if isinstance(raw["order"], int) else 0,
        status=raw["status"],
        title=raw["title"],
        summary=raw["summary"],
        organisation=raw["organisation"],
        program=brief.get("program", ""),
        in_scope=tuple(brief.get("in_scope", [])),
        out_of_scope=tuple(brief.get("out_of_scope", [])),
        rules=tuple(brief.get("rules", [])),
        asset=raw["asset"],
        finding=raw["finding"],
        checks=tuple(checks),
        model=dict(model),
        takeaway=raw["takeaway"],
        fingerprint=fingerprint(raw),
    )


def load_writeups(directory):
    """Read and validate the write-up folder (missing folder: no write-ups)."""
    root = Path(directory)
    if not root.exists():
        return WriteupSet()
    problems = []
    found = {}
    for path in sorted(root.glob("*.json")):
        if path.name == LOCK_NAME:
            continue
        raw = _read_json(path, problems)
        if raw is None:
            continue
        writeup = _parse(path, raw, problems)
        if writeup is not None:
            found[writeup.key] = writeup
    lock = {}
    if (root / LOCK_NAME).exists():
        raw_lock = _read_json(root / LOCK_NAME, problems)
        if (
            isinstance(raw_lock, dict)
            and set(raw_lock) == {"writeups"}
            and isinstance(raw_lock["writeups"], dict)
        ):
            lock = raw_lock["writeups"]
        elif raw_lock is not None:
            problems.append(f'writeups/{LOCK_NAME}: expected {{"writeups": {{...}}}}.')
    if problems:
        raise ContentError(problems)
    ordered = tuple(sorted(found.values(), key=lambda w: (w.order, w.key)))
    return WriteupSet(ordered, lock)


def lock_problems(writeups):
    problems = []
    for writeup in writeups.writeups:
        versions = writeups.lock.get(writeup.key, {})
        locked = versions.get(str(writeup.version))
        if locked is None:
            problems.append(
                f"Write-up {writeup.key} version {writeup.version} is not locked. "
                "Review it, then run journey_lock."
            )
        elif locked != writeup.fingerprint:
            problems.append(
                f"Write-up {writeup.key} version {writeup.version} changed after it was locked. "
                "Published versions never change: give it a new version number."
            )
        if any(int(v) > writeup.version for v in versions):
            problems.append(f"Write-up {writeup.key} has a lower version than one already locked.")
    keys = {w.key for w in writeups.writeups}
    for key in writeups.lock:
        if key not in keys:
            problems.append(f"Locked write-up {key} is missing. Retire write-ups instead of deleting them.")
    return problems


def build_lock(writeups):
    problems = [p for p in lock_problems(writeups) if "not locked" not in p]
    if problems:
        raise ContentError(problems)
    lock = {key: dict(versions) for key, versions in writeups.lock.items()}
    for writeup in writeups.writeups:
        lock.setdefault(writeup.key, {})[str(writeup.version)] = writeup.fingerprint
    return {
        "writeups": {
            k: dict(sorted(v.items(), key=lambda item: int(item[0]))) for k, v in sorted(lock.items())
        }
    }


def write_lock(directory, lock):
    (Path(directory) / LOCK_NAME).write_text(
        json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def directory():
    return Path(settings.JOURNEY_CONTENT_DIR) / "writeups"


@lru_cache(maxsize=4)
def _cached(path):
    return load_writeups(path)


def get_writeups():
    return _cached(str(directory()))


def clear_cache():
    _cached.cache_clear()


# --- checking a draft -----------------------------------------------------------


@dataclass
class Hint:
    section: str
    text: str
    why: str


@dataclass
class Criterion:
    key: str
    label: str
    hints: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.hints


@dataclass
class Review:
    criteria: list
    throttled: bool = False
    newly_completed: bool = False

    @property
    def all_ok(self):
        return not self.throttled and all(c.ok for c in self.criteria)

    @property
    def ok_count(self):
        return sum(1 for c in self.criteria if c.ok)


def _has_any(text, words):
    lowered = text.lower()
    return any(word in lowered for word in words)


def review(writeup, draft):
    """Hints for a draft {section key: text}. Pure: stores nothing."""
    text = {key: (draft.get(key) or "").strip() for key in SECTION_KEYS}
    criteria = {key: Criterion(key, label) for key, label in CRITERIA}

    def hint(criterion, section, message, why):
        criteria[criterion].hints.append(Hint(section, message, why))

    summary = text["summary"]
    if len(summary) < 40:
        hint(
            "clarity",
            "summary",
            "Write one or two full sentences: what is wrong, where, and why it matters.",
            "Triage teams read the summary first and decide where the report goes from it.",
        )
    elif len(summary) > 500:
        hint(
            "clarity",
            "summary",
            "Keep the summary short. Details belong in the sections below.",
            "A long summary hides the one sentence the reader needs.",
        )
    if len(STEP_LINE.findall(text["steps"])) < 3:
        hint(
            "clarity",
            "steps",
            "Give at least three numbered steps (1., 2., 3.) that someone else can follow exactly.",
            "Reproducible steps are the most common thing triage asks for when they are missing.",
        )
    if len(text["evidence"]) < 40:
        hint(
            "evidence",
            "evidence",
            "Describe what you observed in a little more detail.",
            "Evidence lets the organisation confirm the issue without guessing.",
        )
    if UNSAFE_EVIDENCE.search(" ".join(text.values())):
        hint(
            "evidence",
            "evidence",
            "Keep evidence minimal and safe: no attack strings, passwords or secrets. "
            "Describe what you saw instead.",
            "Reports are shared inside the organisation; a description is enough to reproduce the issue.",
        )
    if len(text["impact"]) < 40:
        hint(
            "impact",
            "impact",
            "Explain the impact in a few sentences: what you showed and who could be affected.",
            "Impact is how the organisation judges urgency, so it needs to be concrete.",
        )
    if _has_any(text["impact"] + " " + summary, OVERSTATEMENT):
        hint(
            "impact",
            "impact",
            "Describe what you demonstrated, not the worst case you can imagine. If more may be possible, "
            "say so as something the organisation may want to check.",
            "Overstated impact costs trust and slows triage. The organisation decides final severity.",
        )
    if writeup.asset.lower() not in text["scope"].lower():
        hint(
            "scope",
            "scope",
            f"Name the exact asset you tested: {writeup.asset}.",
            "The organisation needs to see at a glance which system is affected.",
        )
    if not _has_any(text["scope"], IN_SCOPE_WORDS):
        hint(
            "scope",
            "scope",
            "Confirm that the asset is in the program's scope.",
            "Stating scope shows you checked the rules before testing.",
        )
    if len(text["remediation"]) < 30:
        hint(
            "remediation",
            "remediation",
            "Suggest a practical fix in a sentence or two.",
            "A clear suggestion helps the organisation act faster, even if they choose another fix.",
        )
    for check in writeup.checks:
        if not _has_any(text[check.section], check.any):
            hint(check.criterion, check.section, check.hint, check.why)
    return Review([criteria[key] for key in CRITERION_KEYS])
