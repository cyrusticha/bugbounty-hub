"""Every Journey change goes through these functions (decisions D1-D7).

* Answers are checked against the content files and never stored or logged.
* answer_checks is a learning statistic only: nothing reads it to limit
  practice (condition C4). Flood protection lives in journey.throttle.
* A completed progress row is never written again: completion and counting
  use guarded UPDATE statements that only touch rows with no completed_at.
* Milestones are worked out from completions and the locked requirements in
  the content files; nothing about them is stored (condition C3).
* Completions, resets and preference changes are audited. Audit summaries use
  fixed wording plus content keys, never anything the user typed.
"""

from dataclasses import dataclass, field
from datetime import datetime, time

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from audit.models import AuditLog
from audit.services import record_event
from core.permissions import is_platform_admin

from .content import get_content
from .models import Celebration, JourneyPreference, JourneyProgress
from .throttle import allow_check

COMPLETED = "journey.case_completed"
RESET = "journey.practice_reset"
PREFERENCES = "journey.preferences_changed"
TOO_MANY_PINS = f"You can pin up to {JourneyPreference.MAX_PINNED} goals."


# --- who may use the Journey --------------------------------------------------


def is_enabled():
    return bool(settings.JOURNEY_ENABLED)


def can_use(user):
    """Researcher accounts, while the Journey is switched on. Administrators
    do not take part (they see aggregate counts only)."""
    return is_enabled() and user.is_authenticated and not is_platform_admin(user)


_CACHE = "_journey_preference"


def preferences(user):
    """The user's preferences; an unsaved default object when none are stored.

    Read once per request: the result is kept on the user object, so the
    navigation, the dashboard card and the page itself share one query.
    """
    if not user.is_authenticated:
        return JourneyPreference()
    cached = getattr(user, _CACHE, None)
    if cached is None:
        cached = JourneyPreference.objects.filter(user=user).first() or JourneyPreference(user=user)
        setattr(user, _CACHE, cached)
    return cached


def is_visible(user):
    """Show Journey links and panels: switched on, a researcher, and not hidden."""
    return can_use(user) and not preferences(user).hidden


def _check_user(user):
    if not can_use(user):
        raise PermissionDenied


# --- answer checking and completion -------------------------------------------


@dataclass
class Feedback:
    question: object
    chosen: object  # Option or None
    correct: bool


@dataclass
class CheckResult:
    feedback: list = field(default_factory=list)
    all_correct: bool = False
    newly_completed: bool = False
    new_milestones: list = field(default_factory=list)
    throttled: bool = False

    @property
    def correct_count(self):
        return sum(1 for item in self.feedback if item.correct)


def check_answers(user, case, answers, *, request=None):
    """Check one attempt at `case`. `answers` maps question id to option id.

    Unlimited retries: an attempt is refused only by the anti-flood throttle.
    Returns a CheckResult with feedback for every question.
    """
    _check_user(user)
    if not case.is_published:
        raise PermissionDenied
    if not allow_check(user):
        return CheckResult(throttled=True)
    feedback = []
    for question in case.questions:
        chosen = question.option(answers.get(question.id))
        feedback.append(Feedback(question, chosen, bool(chosen and chosen.correct)))
    result = CheckResult(feedback=feedback, all_correct=all(item.correct for item in feedback))

    before = earned_keys(user)
    with transaction.atomic():
        row, _ = JourneyProgress.objects.get_or_create(
            user=user, case_key=case.key, content_version=case.version
        )
        # The learning statistic only counts attempts made before completion.
        JourneyProgress.objects.filter(pk=row.pk, completed_at__isnull=True).update(
            answer_checks=F("answer_checks") + 1
        )
        if result.all_correct:
            result.newly_completed = _complete(user, case, row, request)
    if result.newly_completed:
        result.new_milestones = [
            state for state in milestone_states(user) if state.earned and state.milestone.key not in before
        ]
    return result


def _complete(user, case, row, request):
    updated = JourneyProgress.objects.filter(pk=row.pk, completed_at__isnull=True).update(
        completed_at=timezone.now()
    )
    if updated:
        record_event(
            COMPLETED,
            actor=user,
            target=row,
            summary=f"Practice case {case.key} version {case.version} completed.",
            request=request,
        )
    return bool(updated)


def complete_case_version(user, case, *, request=None):
    """Mark the current version of `case` complete without an attempt (used by
    the demo tools). Idempotent: returns False if it was already complete."""
    _check_user(user)
    with transaction.atomic():
        row, _ = JourneyProgress.objects.get_or_create(
            user=user, case_key=case.key, content_version=case.version
        )
        return _complete(user, case, row, request)


# --- write-up challenges (Phase 3, F26) -------------------------------------------


WRITEUP_CHECKED = "journey.writeup_checked"


def check_writeup(user, writeup, draft, *, request=None):
    """Review a draft write-up. The text is never stored or logged: only an
    attempt count and, once every criterion passes, the completion date."""
    from . import writeups

    _check_user(user)
    if not allow_check(user):
        return writeups.Review([], throttled=True)
    result = writeups.review(writeup, draft)
    with transaction.atomic():
        row, _ = JourneyProgress.objects.get_or_create(
            user=user, case_key=writeup.progress_key, content_version=writeup.version
        )
        JourneyProgress.objects.filter(pk=row.pk, completed_at__isnull=True).update(
            answer_checks=F("answer_checks") + 1
        )
        if result.all_ok:
            updated = JourneyProgress.objects.filter(pk=row.pk, completed_at__isnull=True).update(
                completed_at=timezone.now()
            )
            if updated:
                result.newly_completed = True
                record_event(
                    COMPLETED,
                    actor=user,
                    target=row,
                    summary=f"Write-up challenge {writeup.key} version {writeup.version} completed.",
                    request=request,
                )
    return result


def writeup_states(user, rows=None):
    """[(write-up, status, completed_at)] for every published write-up.
    Status is new, started, completed or updated (an earlier version done)."""
    from . import writeups

    rows = _rows(user) if rows is None else rows
    states = []
    for writeup in writeups.get_writeups().published():
        mine = [r for r in rows if r.case_key == writeup.progress_key]
        current = next((r for r in mine if r.content_version == writeup.version), None)
        if current and current.completed_at:
            states.append((writeup, "completed", current.completed_at))
        elif any(r.completed_at for r in mine):
            states.append((writeup, "updated", None))
        elif current:
            states.append((writeup, "started", None))
        else:
            states.append((writeup, "new", None))
    return states


# --- progress and milestones ---------------------------------------------------


@dataclass
class CaseState:
    case: object
    status: str  # new, started, completed, updated (an earlier version completed)
    completed_at: object = None

    @property
    def is_done(self):
        return self.status in ("completed", "updated")


@dataclass
class MilestoneState:
    milestone: object
    earned_at: object
    done: int
    total: int

    @property
    def earned(self):
        return self.earned_at is not None

    @property
    def percent(self):
        return round(100 * self.done / self.total) if self.total else 0


def _rows(user):
    return list(JourneyProgress.objects.filter(user=user).order_by("case_key", "content_version"))


def case_states(user, rows=None):
    """{case key: CaseState} for every published case."""
    rows = _rows(user) if rows is None else rows
    by_key = {}
    for row in rows:
        by_key.setdefault(row.case_key, []).append(row)
    states = {}
    for case in get_content().published_cases():
        mine = by_key.get(case.key, [])
        current = next((r for r in mine if r.content_version == case.version), None)
        if current and current.completed_at:
            states[case.key] = CaseState(case, "completed", current.completed_at)
        elif any(r.completed_at for r in mine):
            states[case.key] = CaseState(case, "updated", max(r.completed_at for r in mine if r.completed_at))
        elif mine:
            states[case.key] = CaseState(case, "started")
        else:
            states[case.key] = CaseState(case, "new")
    return states


def _first_completion(rows, requirement):
    dates = [
        r.completed_at
        for r in rows
        if r.case_key == requirement.case and r.content_version >= requirement.min_version and r.completed_at
    ]
    return min(dates) if dates else None


def _end_of_day(day):
    return timezone.make_aware(datetime.combine(day, time.max))


def milestone_states(user, rows=None):
    """Every milestone this user can see, with earned date and progress.

    A milestone is earned on the date its last requirement was first met.
    A retired milestone is shown only to users who earned it on or before
    its retired_on date; nobody can earn it afterwards (condition C3).
    """
    rows = _rows(user) if rows is None else rows
    states = []
    for milestone in get_content().milestones:
        firsts = [_first_completion(rows, requirement) for requirement in milestone.requires]
        done = sum(1 for d in firsts if d)
        earned_at = max(firsts) if firsts and all(firsts) else None
        if milestone.is_retired:
            if earned_at is None or earned_at > _end_of_day(milestone.retired_on):
                continue
        states.append(MilestoneState(milestone, earned_at, done, len(firsts)))
    return states


def earned_keys(user, rows=None):
    return {state.milestone.key for state in milestone_states(user, rows) if state.earned}


@dataclass
class Overview:
    chapters: list
    states: dict
    milestones: list
    next_case: object
    done: int
    total: int
    pinned: list

    @property
    def percent(self):
        return round(100 * self.done / self.total) if self.total else 0

    @property
    def earned(self):
        return [state for state in self.milestones if state.earned]


def overview(user):
    """Everything the map, dashboard card and gallery need, in two queries."""
    rows = _rows(user)
    content = get_content()
    states = case_states(user, rows)
    milestones = milestone_states(user, rows)
    chapters = []
    for chapter in content.chapters:
        cases = [states[case.key] for case in chapter.published_cases]
        if cases:
            chapters.append({"chapter": chapter, "cases": cases, "done": sum(1 for s in cases if s.is_done)})
    ordered = [state for item in chapters for state in item["cases"]]
    next_case = next((s for s in ordered if s.status == "started"), None) or next(
        (s for s in ordered if not s.is_done), None
    )
    by_key = {state.milestone.key: state for state in milestones}
    pinned = [by_key[key] for key in preferences(user).pinned if key in by_key]
    return Overview(
        chapters=chapters,
        states=states,
        milestones=milestones,
        next_case=next_case,
        done=sum(1 for s in ordered if s.is_done),
        total=len(ordered),
        pinned=pinned,
    )


def history(user, limit=50):
    """The user's own Journey history, newest first: completions, milestones
    earned and practice resets."""
    rows = _rows(user)
    content = get_content()
    events = []
    from . import writeups

    for row in rows:
        if row.completed_at:
            if row.case_key.startswith(writeups.PROGRESS_PREFIX):
                writeup = writeups.get_writeups().get(row.case_key.removeprefix(writeups.PROGRESS_PREFIX))
                title = writeup.title if writeup else row.case_key
                events.append((row.completed_at, "writeup", f"Completed the write-up challenge “{title}”"))
                continue
            case = content.case(row.case_key)
            title = case.title if case else row.case_key
            events.append((row.completed_at, "case", f"Completed “{title}” (version {row.content_version})"))
    for state in milestone_states(user, rows):
        if state.earned:
            events.append((state.earned_at, "milestone", f"Earned {state.milestone.title}"))
    for entry in AuditLog.objects.filter(actor=user, action=RESET).order_by("-created_at")[:limit]:
        events.append((entry.created_at, "reset", "Reset practice progress"))
    events.sort(key=lambda event: event[0], reverse=True)
    return events[:limit]


# --- preferences and reset ----------------------------------------------------


def _save_preferences(user, preference, summary, request):
    preference.full_clean()
    preference.save()
    setattr(user, _CACHE, preference)
    record_event(PREFERENCES, actor=user, target=preference, summary=summary, request=request)
    return preference


@transaction.atomic
def set_preferences(user, *, hidden, celebration, request=None):
    """Change hide and celebration settings. Returns (preference, changed)."""
    if not (user.is_authenticated and is_enabled() and not is_platform_admin(user)):
        raise PermissionDenied
    if celebration not in Celebration.values:
        raise ValidationError("Choose a celebration level.")
    preference = preferences(user)
    if preference.pk and preference.hidden == hidden and preference.celebration == celebration:
        return preference, False
    if not preference.pk and not hidden and celebration == Celebration.FULL:
        return preference, False  # still the defaults: nothing to store
    preference.hidden = bool(hidden)
    preference.celebration = celebration
    summary = f"Journey preferences changed: hidden={'yes' if hidden else 'no'}, celebration={celebration}."
    return _save_preferences(user, preference, summary, request), True


@transaction.atomic
def pin(user, milestone_key, *, request=None):
    _check_user(user)
    visible = {state.milestone.key: state for state in milestone_states(user)}
    state = visible.get(milestone_key)
    if state is None or state.milestone.is_retired:
        raise ValidationError("That goal is not available.")
    preference = preferences(user)
    pinned = [key for key in preference.pinned if key in visible]
    if milestone_key in pinned:
        return preference
    if len(pinned) >= JourneyPreference.MAX_PINNED:
        raise ValidationError(TOO_MANY_PINS)
    preference.pinned = [*pinned, milestone_key]
    return _save_preferences(user, preference, f"Journey goal pinned: {milestone_key}.", request)


@transaction.atomic
def unpin(user, milestone_key, *, request=None):
    _check_user(user)
    preference = preferences(user)
    if milestone_key not in preference.pinned:
        return preference
    preference.pinned = [key for key in preference.pinned if key != milestone_key]
    return _save_preferences(user, preference, f"Journey goal unpinned: {milestone_key}.", request)


@transaction.atomic
def reset_practice(user, *, request=None):
    """Delete the caller's own progress rows, and nothing else (decision D6).
    Milestones disappear with them because they are derived. Returns the
    number of rows deleted."""
    if not (user.is_authenticated and is_enabled() and not is_platform_admin(user)):
        raise PermissionDenied
    deleted, _ = JourneyProgress.objects.filter(user=user).delete()
    record_event(
        RESET, actor=user, summary=f"Practice progress reset ({deleted} record(s) deleted).", request=request
    )
    return deleted


# --- administrator metrics (aggregate only) ------------------------------------


def aggregate_metrics():
    """Counts only: never a per-user row (decision D6)."""
    from django.db.models import Count, Q

    content = get_content()
    rows = JourneyProgress.objects.all()
    per_case = {
        item["case_key"]: item
        for item in rows.values("case_key").annotate(
            started=Count("user", distinct=True),
            completed=Count("user", filter=Q(completed_at__isnull=False), distinct=True),
        )
    }
    cases = []
    for chapter in content.chapters:
        for case in chapter.published_cases:
            item = per_case.get(case.key, {})
            cases.append(
                {
                    "chapter": chapter,
                    "case": case,
                    "started": item.get("started", 0),
                    "completed": item.get("completed", 0),
                }
            )
    return {
        "participants": rows.values("user").distinct().count(),
        "completers": rows.filter(completed_at__isnull=False).values("user").distinct().count(),
        "completions": rows.filter(completed_at__isnull=False).count(),
        "hidden": JourneyPreference.objects.filter(hidden=True).count(),
        "cases": cases,
    }


# Pilot indicators (roadmap: Phase 2 "done when"). Platform-wide shares of
# triage decisions, never per researcher.
PILOT_STATUSES = ("needs_info", "out_of_scope", "not_reproducible")
DECISION_STATUSES = (
    "needs_info",
    "accepted",
    "duplicate",
    "rejected",
    "out_of_scope",
    "not_reproducible",
    "informational",
)


def pilot_indicators(now=None, days=30):
    """For the last `days` days and the `days` before: how many triage
    decisions there were, and what share of them were Needs information,
    Out of scope and Not reproducible. Two aggregate queries."""
    from datetime import timedelta

    from django.db.models import Count, Q

    from reports.models import ReportStatus, StatusChange

    now = now or timezone.now()
    span = timedelta(days=days)
    periods = []
    for label, start, end in (("Previous", now - 2 * span, now - span), ("Latest", now - span, now)):
        counts = StatusChange.objects.filter(
            created_at__gte=start, created_at__lt=end, to_status__in=DECISION_STATUSES
        ).aggregate(
            total=Count("pk"),
            **{status: Count("pk", filter=Q(to_status=status)) for status in PILOT_STATUSES},
        )
        total = counts["total"]
        shares = [
            (
                ReportStatus(status).label,
                counts[status],
                round(100 * counts[status] / total) if total else None,
            )
            for status in PILOT_STATUSES
        ]
        periods.append(
            {"label": f"{label} {days} days", "start": start, "end": end, "total": total, "shares": shares}
        )
    return periods
