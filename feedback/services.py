"""Feedback services (owner decisions D8 and D9).

Every write goes through this module inside a transaction and is audited.
The organization always comes from the signed-in owner, never from the URL.
"""

from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from audit.services import record_event
from core.permissions import is_platform_admin
from reports.models import Report, ReportStatus
from reports.services import is_organization_member

from .models import COACHING_STATUSES, ReasonTemplate, ThankYouNote
from .outcomes import EXPLANATIONS, PRACTICE_FOR, REVIEWED, SEVERITY_PRACTICE

TEMPLATE_CREATED = "feedback.template_created"
TEMPLATE_CHANGED = "feedback.template_changed"
TEMPLATE_DELETED = "feedback.template_deleted"
THANKS_SENT = "feedback.thanks_sent"

THANKABLE = {ReportStatus.ACCEPTED, ReportStatus.RESOLVED}


def is_enabled():
    return bool(settings.FEEDBACK_ENABLED)


def can_use(user):
    """Signed-in, active, not a platform administrator, switched on."""
    return bool(
        is_enabled()
        and user is not None
        and user.is_authenticated
        and user.is_active
        and not is_platform_admin(user)
    )


# --- coaching reason templates (F17) --------------------------------------------------


def templates_for(organization):
    return ReasonTemplate.objects.filter(organization=organization)


def _clean_template(organization, status, title, body, exclude_pk=None):
    title, body = (title or "").strip(), (body or "").strip()
    errors = {}
    if status not in COACHING_STATUSES:
        errors["status"] = "Choose one of the listed outcomes."
    if not title:
        errors["title"] = "Give the template a short title."
    elif len(title) > 80:
        errors["title"] = "Keep the title under 80 characters."
    if not body:
        errors["body"] = "Write the template text."
    elif len(body) > 2000:
        errors["body"] = "Keep the text under 2,000 characters."
    clash = templates_for(organization).filter(title__iexact=title)
    if exclude_pk is not None:
        clash = clash.exclude(pk=exclude_pk)
    if title and clash.exists():
        errors["title"] = "Another template already has this title."
    if errors:
        raise ValidationError(errors)
    return title, body


@transaction.atomic
def create_template(user, organization, *, status, title, body, request=None):
    if templates_for(organization).count() >= ReasonTemplate.MAX_PER_ORGANIZATION:
        raise ValidationError(
            f"An organization can keep up to {ReasonTemplate.MAX_PER_ORGANIZATION} templates."
        )
    title, body = _clean_template(organization, status, title, body)
    try:
        with transaction.atomic():
            template = ReasonTemplate.objects.create(
                organization=organization, status=status, title=title, body=body
            )
    except IntegrityError as error:
        raise ValidationError({"title": "Another template already has this title."}) from error
    record_event(
        TEMPLATE_CREATED,
        actor=user,
        target=organization,
        summary=f"Coaching template created: {title}",
        request=request,
    )
    return template


@transaction.atomic
def update_template(user, template, *, status, title, body, request=None):
    title, body = _clean_template(template.organization, status, title, body, exclude_pk=template.pk)
    template.status, template.title, template.body = status, title, body
    template.save()
    record_event(
        TEMPLATE_CHANGED,
        actor=user,
        target=template.organization,
        summary=f"Coaching template changed: {title}",
        request=request,
    )
    return template


@transaction.atomic
def delete_template(user, template, *, request=None):
    title, organization = template.title, template.organization
    template.delete()
    record_event(
        TEMPLATE_DELETED,
        actor=user,
        target=organization,
        summary=f"Coaching template deleted: {title}",
        request=request,
    )


# --- thank-you notes (F18) ------------------------------------------------------------


def can_thank(user, report):
    return (
        is_enabled()
        and report.status in THANKABLE
        and is_organization_member(user, report)
        and not ThankYouNote.objects.filter(report=report).exists()
    )


@transaction.atomic
def send_thanks(user, report, *, body, request=None):
    """One optional, private note per Accepted or Resolved report. It cannot
    be edited afterwards, and it is never counted anywhere."""
    if not is_organization_member(user, report):
        raise PermissionDenied
    current = Report.objects.select_for_update().get(pk=report.pk)
    if current.status not in THANKABLE:
        raise ValidationError("Thank-you notes can be sent on Accepted or Resolved reports.")
    body = (body or "").strip()
    if not body:
        raise ValidationError({"body": "Write a short note, or leave this out."})
    if len(body) > ThankYouNote.MAX_LENGTH:
        raise ValidationError({"body": f"Keep the note under {ThankYouNote.MAX_LENGTH} characters."})
    if ThankYouNote.objects.filter(report=current).exists():
        raise ValidationError("A thank-you note was already sent for this report.")
    note = ThankYouNote.objects.create(report=current, author=user, body=body)
    record_event(THANKS_SENT, actor=user, target=current, summary="Thank-you note sent", request=request)
    return note


# --- report outcomes, explained (F19, D9 reduced form) --------------------------------


@dataclass(frozen=True)
class Outcome:
    report: Report
    explanation: str
    reason: str
    decided_at: object
    severity_differs: bool
    practice_key: str | None


def practice_key_for(status, suggested=None, final=None):
    if (
        status in (ReportStatus.ACCEPTED, ReportStatus.RESOLVED)
        and suggested
        and final
        and suggested != final
    ):
        return SEVERITY_PRACTICE
    return PRACTICE_FOR.get(status)


def outcomes(user):
    """One entry per reviewed report of the user's, newest decision first.
    Deliberately no totals, rates, trends or scores (D9)."""
    reports = (
        Report.objects.for_researcher(user)
        .filter(status__in=REVIEWED)
        .select_related("program__organization")
        .prefetch_related("status_changes")
        .order_by("-updated_at")
    )
    result = []
    for report in reports:
        changes = sorted(report.status_changes.all(), key=lambda change: change.created_at)
        decision = next((c for c in reversed(changes) if c.to_status == report.status), None)
        differs = bool(
            report.suggested_severity
            and report.final_severity
            and report.suggested_severity != report.final_severity
        )
        result.append(
            Outcome(
                report=report,
                explanation=EXPLANATIONS[report.status],
                reason=decision.reason if decision else "",
                decided_at=decision.created_at if decision else report.updated_at,
                severity_differs=differs,
                practice_key=practice_key_for(
                    report.status, report.suggested_severity, report.final_severity
                ),
            )
        )
    result.sort(key=lambda item: item.decided_at or timezone.now(), reverse=True)
    return result
