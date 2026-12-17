"""The report workflow (Revision 4 sections 1.6-1.8 and 2.6).

Every change to a report goes through one of these functions. Each one:
1. checks the actor may do this to this report;
2. opens a transaction and re-reads the report (SQLite takes its write lock at
   BEGIN IMMEDIATE; select_for_update locks the row on PostgreSQL);
3. checks the report is still in the status the user saw (expected_status);
4. validates the input;
5. saves the change with its history row and audit entry.
If any step fails nothing is saved.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from audit.services import record_event
from core.permissions import is_platform_admin, user_organization_ids
from programs.models import Program, ProgramStatus, ScopeAsset, Severity, VulnerabilityCategory
from programs.money import check_minor, format_money

from .models import (
    CONTENT_FIELDS,
    OUTCOME_STATUSES,
    REQUIRED_TEXT_FIELDS,
    Dispute,
    HistoryImmutableError,
    Message,
    Report,
    ReportReferenceCounter,
    ReportStatus,
    RewardDecision,
    SeverityChange,
    StatusChange,
)

S = ReportStatus
SAVE_FAILED = "The change could not be saved. Please try again."
STALE = "This report changed since you opened the page. Reload it and try again."
CLOSED = "Closed reports are read-only."
RESEARCHER_REPLIED = "Researcher replied"
TEXT_FIELDS = (*REQUIRED_TEXT_FIELDS, "remediation")

# Allowed status changes made by the organization (section 1.7). Draft ->
# Submitted is submit(); Needs information -> Triaging also happens
# automatically when the researcher replies; Closed -> Triaging is an
# administrator action after a dispute (G3).
TRANSITIONS = {
    S.SUBMITTED: {S.TRIAGING, S.NEEDS_INFO, S.ACCEPTED, *OUTCOME_STATUSES},
    S.TRIAGING: {S.NEEDS_INFO, S.ACCEPTED, *OUTCOME_STATUSES},
    S.NEEDS_INFO: {S.TRIAGING},
    S.ACCEPTED: {S.RESOLVED},
    S.RESOLVED: {S.CLOSED},
    **{outcome: {S.CLOSED, S.TRIAGING} for outcome in OUTCOME_STATUSES},
}


def allowed_transitions(status):
    return TRANSITIONS.get(status, set())


def reason_required(from_status, to_status):
    """Outcome statuses need a reason, and so does reopening an outcome."""
    return to_status in OUTCOME_STATUSES or (from_status in OUTCOME_STATUSES and to_status == S.TRIAGING)


def _atomic(func):
    def wrapper(*args, **kwargs):
        try:
            with transaction.atomic():
                return func(*args, **kwargs)
        except IntegrityError as error:
            raise ValidationError(SAVE_FAILED) from error
        except HistoryImmutableError as error:
            raise ValidationError(str(error)) from error

    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


# --- who may do what -----------------------------------------------------------


def reporting_refusal(user, program):
    """Why `user` may not report to `program` right now, or None if they may.

    FR-REPORT-07 (program must be Published and not suspended) and FR-REPORT-11
    (no self-reporting; administrators never report). Checked when the form
    opens, when a draft is saved and when it is submitted.
    """
    if not user.is_authenticated:
        return "Sign in to report a vulnerability."
    if not user.is_active:
        return "This account is not active."
    if is_platform_admin(user):
        return "Administrators cannot submit reports."
    if program.organization_id in user_organization_ids(user):
        return "You cannot report to a program of your own organization."
    if program.status != ProgramStatus.PUBLISHED or program.is_suspended or program.organization.is_suspended:
        return "This program is not accepting reports."
    return None


def _check_can_report(user, program):
    refusal = reporting_refusal(user, program)
    if refusal:
        raise ValidationError(refusal)


def is_organization_member(user, report):
    return user.is_authenticated and report.program.organization_id in user_organization_ids(user)


def _lock(report):
    return Report.objects.select_for_update().select_related("program__organization").get(pk=report.pk)


def _check_expected(current, expected_status):
    if expected_status != current.status:
        raise ValidationError(STALE)


def _require_owner(user, report):
    if not user.is_authenticated or not user.is_active or not is_organization_member(user, report):
        raise PermissionDenied


def _require_author(user, report):
    if not user.is_authenticated or not user.is_active or report.researcher_id != user.pk:
        raise PermissionDenied


# --- drafts --------------------------------------------------------------------


def _apply_content(report, program, data):
    """Copy the form's content onto the draft, checking any chosen asset and
    category. Only lengths and these checks apply to drafts (FR-REPORT-01)."""
    errors = {}
    asset = data.get("asset")
    if asset is not None:
        valid = ScopeAsset.objects.filter(
            pk=asset.pk, program=program, in_scope=True, is_retired=False
        ).exists()
        if not valid:
            errors["asset"] = "Choose one of this program's in-scope assets."
    category = data.get("category")
    if (
        category is not None
        and not VulnerabilityCategory.objects.filter(pk=category.pk, is_active=True).exists()
    ):
        errors["category"] = "Choose an active category."
    severity = data.get("suggested_severity") or None
    if severity is not None and severity not in Severity.values:
        errors["suggested_severity"] = "Choose a severity."
    if errors:
        raise ValidationError(errors)
    for field in CONTENT_FIELDS:
        if field in TEXT_FIELDS:
            setattr(report, field, (data.get(field) or "").strip())
    report.asset, report.category, report.suggested_severity = asset, category, severity
    report.full_clean(exclude=["program", "researcher"])


@_atomic
def create_draft(user, program, data):
    """Start a report on a Published program; every content field may be empty."""
    program = Program.objects.select_related("organization").get(pk=program.pk)
    _check_can_report(user, program)
    report = Report(program=program, researcher=user)
    _apply_content(report, program, data)
    report.save()
    return report


@_atomic
def save_draft(user, report, data):
    _require_author(user, report)
    current = _lock(report)
    if not current.is_draft:
        raise ValidationError("Submitted reports cannot be edited. Add information as a message instead.")
    _check_can_report(user, current.program)
    _apply_content(current, current.program, data)
    current.save()
    return current


@_atomic
def delete_draft(user, report):
    _require_author(user, report)
    current = _lock(report)
    if not current.is_draft:
        raise ValidationError("Only drafts can be deleted.")
    current.delete()


# --- submission ------------------------------------------------------------------


def next_reference(year):
    """BB-2026-00042: one UPDATE with F() inside the submit transaction, so two
    submissions can never get the same number (section 3.4)."""
    ReportReferenceCounter.objects.get_or_create(year=year)
    ReportReferenceCounter.objects.filter(year=year).update(last_number=F("last_number") + 1)
    number = ReportReferenceCounter.objects.get(year=year).last_number
    return f"BB-{year}-{number:05d}"


def submission_errors(report):
    """Field errors that block submission (FR-REPORT-02, FR-REPORT-03)."""
    errors = {}
    for field in REQUIRED_TEXT_FIELDS:
        if not getattr(report, field).strip():
            errors[field] = "Required to submit."
    for field in ("asset", "category", "suggested_severity"):
        if getattr(report, field) in (None, ""):
            errors[field] = "Required to submit."
    return errors


@_atomic
def submit(user, report, data, *, declaration, request=None):
    """Draft -> Submitted. Saves the latest content first, then checks everything
    section 2.6 lists, snapshots the asset and links the program revision."""
    _require_author(user, report)
    current = _lock(report)
    if not current.is_draft:
        raise ValidationError("This report has already been submitted.")
    program = Program.objects.select_for_update().select_related("organization").get(pk=current.program_id)
    _check_can_report(user, program)
    _apply_content(current, program, data)
    errors = submission_errors(current)
    if not declaration:
        errors["declaration"] = "Confirm that you followed the program rules."
    if errors:
        raise ValidationError(errors)

    revision = program.revisions.get(number=program.current_revision)
    in_revision = {a["id"] for a in revision.snapshot["assets"] if a["in_scope"] and not a["is_retired"]}
    if current.asset_id not in in_revision:
        raise ValidationError({"asset": "This asset is not in scope in the program's current rules."})

    now = timezone.now()
    asset = current.asset
    current.asset_type_snapshot = asset.asset_type
    current.asset_identifier_snapshot = asset.identifier
    current.asset_notes_snapshot = asset.notes
    current.asset_in_scope_snapshot = asset.in_scope
    current.program_revision = revision
    current.rules_acknowledged_at = now
    current.submitted_at = now
    current.reference = next_reference(timezone.localtime(now).year)
    current.status = S.SUBMITTED
    current.save()
    StatusChange.objects.create(report=current, from_status=S.DRAFT, to_status=S.SUBMITTED, actor=user)
    record_event("report.submitted", actor=user, target=current, summary="Report submitted", request=request)
    return current


# --- organization actions --------------------------------------------------------


def _record_status(current, new_status, actor, reason, request, *, counts_as_response):
    old = current.status
    now = timezone.now()
    current.status = new_status
    if counts_as_response and current.first_response_at is None:
        current.first_response_at = now
    if current.triaged_at is None and (new_status == S.ACCEPTED or new_status in OUTCOME_STATUSES):
        current.triaged_at = now
    if new_status == S.RESOLVED and current.resolved_at is None:
        current.resolved_at = now
    if new_status == S.CLOSED and current.closed_at is None:
        current.closed_at = now
    current.save()
    StatusChange.objects.create(
        report=current, from_status=old, to_status=new_status, actor=actor, reason=reason
    )
    record_event(
        "report.status_changed",
        actor=actor,
        target=current,
        summary=f"Report status changed from {S(old).label} to {S(new_status).label}",
        request=request,
    )


@_atomic
def change_status(user, report, *, new_status, expected_status, reason="", duplicate_of=None, request=None):
    """An organization owner moves a submitted report (section 1.7)."""
    _require_owner(user, report)
    current = _lock(report)
    _check_expected(current, expected_status)
    if new_status not in allowed_transitions(current.status):
        raise ValidationError("That status change is not allowed.")
    reason = (reason or "").strip()
    if reason_required(current.status, new_status) and not reason:
        raise ValidationError({"reason": "Give a reason for this decision."})
    if len(reason) > 2000:
        raise ValidationError({"reason": "Keep the reason under 2,000 characters."})
    if new_status == S.ACCEPTED and not current.final_severity:
        raise ValidationError("Set the final severity before accepting the report.")
    if new_status == S.DUPLICATE:
        valid = (
            duplicate_of is not None
            and duplicate_of.pk != current.pk
            and Report.objects.submitted().filter(pk=duplicate_of.pk, program_id=current.program_id).exists()
        )
        if not valid:
            raise ValidationError({"duplicate_of": "Choose the original report from this program."})
        current.duplicate_of = duplicate_of
    elif new_status == S.TRIAGING:
        current.duplicate_of = None  # reopening a Duplicate clears its original
    _record_status(current, new_status, user, reason, request, counts_as_response=True)
    return current


@_atomic
def set_severity(user, report, *, severity, reason, request=None):
    """FR-TRIAGE-06: the organization's final severity, with a reason. The
    researcher's suggestion is kept separately."""
    _require_owner(user, report)
    current = _lock(report)
    if current.is_draft or current.is_closed:
        raise ValidationError("Severity can only be set on open submitted reports.")
    if severity not in Severity.values:
        raise ValidationError({"severity": "Choose a severity."})
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason for the severity."})
    if severity == current.final_severity:
        raise ValidationError({"severity": "The report already has this severity."})
    old = current.final_severity
    current.final_severity, current.severity_reason = severity, reason
    current.save()
    SeverityChange.objects.create(
        report=current, from_severity=old, to_severity=severity, actor=user, reason=reason
    )
    record_event(
        "report.severity_changed",
        actor=user,
        target=current,
        summary=f"Final severity set to {Severity(severity).label}",
        request=request,
    )
    return current


# --- messages ----------------------------------------------------------------------


@_atomic
def add_message(user, report, *, body, visibility=Message.Visibility.PUBLIC, request=None):
    """FR-MSG-01 to 04. Researchers post public messages on their own reports;
    the organization owner posts public messages or internal notes. A
    researcher's reply to Needs information returns the report to Triaging."""
    is_owner = is_organization_member(user, report)
    is_author = user.is_authenticated and report.researcher_id == user.pk
    # FR-DISPUTE-02: an administrator posts messages visible to both sides, only
    # while a dispute on the report is open (also on Closed reports).
    is_dispute_admin = is_platform_admin(user) and open_dispute_for(report) is not None
    if not user.is_active or not (is_owner or is_author or is_dispute_admin):
        raise PermissionDenied
    if visibility == Message.Visibility.INTERNAL and not is_owner:
        raise PermissionDenied
    if visibility not in Message.Visibility.values:
        raise ValidationError({"visibility": "Choose who can see this message."})
    current = _lock(report)
    if current.is_draft:
        raise ValidationError("Messages can be added once the report is submitted.")
    if current.is_closed and not is_dispute_admin:
        raise ValidationError(CLOSED)
    body = (body or "").strip()
    if not body:
        raise ValidationError({"body": "Write a message."})
    if len(body) > 5000:
        raise ValidationError({"body": "Keep messages under 5,000 characters."})
    message = Message.objects.create(report=current, author=user, body=body, visibility=visibility)
    if is_owner and visibility == Message.Visibility.PUBLIC and current.first_response_at is None:
        current.first_response_at = message.created_at
        current.save(update_fields=["first_response_at", "updated_at"])
    if is_author and current.status == S.NEEDS_INFO:
        # Not an organization response, so it never sets first_response_at.
        _record_status(current, S.TRIAGING, user, RESEARCHER_REPLIED, request, counts_as_response=False)
    return message


# --- rewards (FR-REWARD-01) ----------------------------------------------------------

REWARDABLE = {S.ACCEPTED, S.RESOLVED}


def _reward_summary(reward):
    if reward.decision == RewardDecision.Decision.AWARDED:
        return f"Awarded {format_money(reward.amount_minor, reward.currency)}"
    return "Not eligible"


@_atomic
def record_reward(user, report, *, decision, amount_minor=None, note="", request=None):
    """Record or change the reward decision on an Accepted or Resolved report.
    Awarded needs an amount above 0 in the program's currency; Not eligible has
    no amount. Editable until the report is Closed. No money moves."""
    _require_owner(user, report)
    current = _lock(report)
    if current.status not in REWARDABLE:
        raise ValidationError("Rewards can be recorded on Accepted or Resolved reports.")
    note = (note or "").strip()
    if len(note) > 2000:
        raise ValidationError({"note": "Keep the note under 2,000 characters."})
    currency = current.program.reward_currency
    if decision == RewardDecision.Decision.AWARDED:
        if amount_minor is None or amount_minor <= 0:
            raise ValidationError({"amount": "Enter an amount above 0."})
        check_minor(amount_minor, currency)
    elif decision == RewardDecision.Decision.NOT_ELIGIBLE:
        amount_minor, currency = None, ""
    else:
        raise ValidationError({"decision": "Choose a decision."})
    reward = RewardDecision.objects.filter(report=current).first()
    old = _reward_summary(reward) if reward else None
    if reward is None:
        reward = RewardDecision(report=current, decided_by=user, decided_at=timezone.now())
    reward.decision, reward.amount_minor, reward.currency, reward.note = (
        decision,
        amount_minor,
        currency,
        note,
    )
    reward.decided_by, reward.decided_at = user, timezone.now()
    reward.full_clean(exclude=["report"])
    reward.save()
    new = _reward_summary(reward)
    summary = f"Reward decision: {new}" if old is None else f"Reward decision changed from {old} to {new}"
    record_event("report.reward_recorded", actor=user, target=current, summary=summary, request=request)
    return reward


# --- disputes (FR-DISPUTE-01/02) -----------------------------------------------------

DISPUTABLE = set(OUTCOME_STATUSES) | {S.CLOSED}


def open_dispute_for(report):
    return Dispute.objects.filter(report_id=report.pk, status=Dispute.Status.OPEN).first()


def can_dispute(user, report):
    return (
        user.is_authenticated
        and report.researcher_id == user.pk
        and report.status in DISPUTABLE
        and open_dispute_for(report) is None
    )


@_atomic
def open_dispute(user, report, *, reason, request=None):
    """The researcher contests an outcome or a Closed report, with a reason.
    One open dispute per report."""
    _require_author(user, report)
    current = _lock(report)
    if current.status not in DISPUTABLE:
        raise ValidationError("Only outcome decisions and closed reports can be disputed.")
    if open_dispute_for(current) is not None:
        raise ValidationError("This report already has an open dispute.")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Explain why you dispute the outcome."})
    if len(reason) > 5000:
        raise ValidationError({"reason": "Keep the reason under 5,000 characters."})
    dispute = Dispute.objects.create(report=current, raised_by=user, reason=reason)
    record_event(
        "report.dispute_opened", actor=user, target=current, summary="Dispute opened", request=request
    )
    return dispute


@_atomic
def resolve_dispute(user, dispute, *, resolution, reopen=False, request=None):
    """An administrator closes the dispute with an outcome note; optionally the
    report goes back to Triaging (section 1.7: only administrators reopen
    Closed reports, and only through a dispute)."""
    if not (user.is_authenticated and user.is_active and is_platform_admin(user)):
        raise PermissionDenied
    current = Dispute.objects.select_for_update().get(pk=dispute.pk)
    if not current.is_open:
        raise ValidationError("This dispute is already resolved.")
    resolution = (resolution or "").strip()
    if not resolution:
        raise ValidationError({"resolution": "Write the outcome of the dispute."})
    if len(resolution) > 5000:
        raise ValidationError({"resolution": "Keep the outcome under 5,000 characters."})
    report = _lock(current.report)
    if reopen:
        if report.status not in DISPUTABLE:
            raise ValidationError("Only outcome decisions and closed reports can be reopened.")
        report.duplicate_of = None
        _record_status(
            report,
            S.TRIAGING,
            user,
            "Reopened by an administrator after a dispute.",
            request,
            counts_as_response=False,
        )
    current.status = Dispute.Status.RESOLVED
    current.resolution, current.reopened = resolution, bool(reopen)
    current.resolved_by, current.resolved_at = user, timezone.now()
    current.save()
    summary = "Dispute resolved; report reopened" if reopen else "Dispute resolved"
    record_event("dispute.resolved", actor=user, target=report, summary=summary, request=request)
    return current
