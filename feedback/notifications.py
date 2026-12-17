"""The notification centre (F16), computed from existing report history.

Nothing writes notifications: each one is a row that already exists (a status
change, a public message, a reward decision, a dispute, a thank-you note or a
new submission). Only the user's read marker is stored. A notification shows
the report reference, the kind of event and the time, never report content,
and links to a page that checks permission again.

Phase 3 adds two computed extras: the optional practice reminder
(feedback/reminders.py) and a curated recognition award (showcase app).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone

from core.permissions import owned_organization
from reports.models import Dispute, Message, Report, ReportStatus, RewardDecision, StatusChange

from .models import NotificationCursor, ThankYouNote

# Without a read marker, "new" means the last 30 days.
DEFAULT_WINDOW = timedelta(days=30)
LIST_LIMIT = 50


@dataclass(frozen=True)
class Notification:
    when: datetime
    reference: str
    text: str
    url: str
    is_new: bool


def organization_for(user):
    """The user's own organization, cached on the user object for one request."""
    if not hasattr(user, "_feedback_organization"):
        user._feedback_organization = owned_organization(user)
    return user._feedback_organization


def load_markers(user):
    """The read marker and the reminder preference, in one query, cached on
    the user object for one request."""
    if hasattr(user, "_feedback_last_read") and hasattr(user, "_feedback_reminder"):
        return
    from django.contrib.auth import get_user_model

    found = (
        get_user_model()
        .objects.filter(pk=user.pk)
        .select_related("notification_cursor", "reminder_preference")
        .only("pk", "notification_cursor__last_read_at", *REMINDER_FIELDS)
        .first()
    )
    cursor = getattr(found, "notification_cursor", None) if found else None
    user._feedback_last_read = cursor.last_read_at if cursor else None
    user._feedback_reminder = getattr(found, "reminder_preference", None) if found else None


REMINDER_FIELDS = (
    "reminder_preference__id",
    "reminder_preference__user_id",
    "reminder_preference__enabled",
    "reminder_preference__interval_days",
    "reminder_preference__starts_at",
    "reminder_preference__updated_at",
)


def last_read(user):
    load_markers(user)
    return user._feedback_last_read


def _sources(user):
    """(queryset, time field, text, link name) for every kind of event the
    user may hear about. The researcher's own actions are never included."""
    public = Message.Visibility.PUBLIC
    mine = {"report__researcher": user}
    sources = [
        (StatusChange.objects.filter(**mine).exclude(actor=user), "created_at", "status", "reports:detail"),
        (
            Message.objects.filter(**mine, visibility=public).exclude(author=user),
            "created_at",
            "message",
            "reports:detail",
        ),
        (RewardDecision.objects.filter(**mine), "decided_at", "reward", "reports:detail"),
        (
            Dispute.objects.filter(**mine, resolved_at__isnull=False),
            "resolved_at",
            "dispute_resolved",
            "reports:detail",
        ),
        (ThankYouNote.objects.filter(**mine), "created_at", "thanks", "reports:detail"),
    ]
    organization = organization_for(user)
    if organization is not None:
        ours = {"report__program__organization": organization}
        sources += [
            (
                Report.objects.submitted()
                .filter(program__organization=organization, submitted_at__isnull=False)
                .exclude(researcher=user),
                "submitted_at",
                "submitted",
                "reports:triage_detail",
            ),
            (
                StatusChange.objects.filter(**ours)
                .exclude(actor=user)
                .exclude(from_status=ReportStatus.DRAFT)
                .exclude(report__researcher=user),
                "created_at",
                "status",
                "reports:triage_detail",
            ),
            (
                Message.objects.filter(**ours, visibility=public)
                .exclude(author=user)
                .exclude(report__researcher=user),
                "created_at",
                "message",
                "reports:triage_detail",
            ),
            (
                Dispute.objects.filter(**ours).exclude(report__researcher=user),
                "created_at",
                "dispute_opened",
                "reports:triage_detail",
            ),
            (
                Dispute.objects.filter(**ours, resolved_at__isnull=False).exclude(report__researcher=user),
                "resolved_at",
                "dispute_resolved",
                "reports:triage_detail",
            ),
        ]
    return sources


def _since(user):
    return last_read(user) or timezone.now() - DEFAULT_WINDOW


def _extras(user, since):
    """Phase 3 items that are not report events: at most one practice
    reminder, and recognition awards. Both link to the user's own pages."""
    from django.conf import settings

    from . import reminders

    items = []
    reminder = reminders.notification(user, since)
    if reminder is not None:
        items.append(reminder)
    if settings.SHOWCASE_ENABLED:
        from showcase.models import RecognitionAward

        for award in RecognitionAward.objects.filter(user=user, revoked_at__isnull=True).only(
            "key", "awarded_at"
        )[:LIST_LIMIT]:
            items.append(
                Notification(
                    when=award.awarded_at,
                    reference="",
                    text=f"You received the “{award.title}” recognition",
                    url=reverse("showcase:manage"),
                    is_new=award.awarded_at > since,
                )
            )
    return items


def unread_count(user):
    """How many events arrived since the read marker: one query for report
    events, plus the Phase 3 extras."""
    since = _since(user)
    parts = [
        qs.filter(**{f"{field}__gt": since}).order_by().values_list(field)
        for qs, field, _, _ in _sources(user)
    ]
    count = parts[0].union(*parts[1:], all=True).count()
    return count + sum(1 for item in _extras(user, since) if item.is_new)


def _text(kind, item, reference):
    if kind == "status":
        return f"{reference} changed to {ReportStatus(item.to_status).label}"
    return {
        "message": f"New message on {reference}",
        "reward": f"Reward decision recorded on {reference}",
        "dispute_opened": f"Dispute opened on {reference}",
        "dispute_resolved": f"Dispute on {reference} resolved",
        "thanks": f"Thank-you note on {reference}",
        "submitted": f"New report {reference} submitted",
    }[kind]


def recent(user, limit=LIST_LIMIT):
    """The newest notifications, newest first."""
    since = _since(user)
    items = []
    for queryset, field, kind, link in _sources(user):
        if kind == "submitted":
            rows = queryset.only("reference", field).order_by(f"-{field}")[:limit]
            pairs = [(row, row) for row in rows]
        else:
            rows = (
                queryset.select_related("report")
                .only("report__reference", field, *(("to_status",) if kind == "status" else ()))
                .order_by(f"-{field}")[:limit]
            )
            pairs = [(row, row.report) for row in rows]
        for row, report in pairs:
            when = getattr(row, field)
            items.append(
                Notification(
                    when=when,
                    reference=report.reference,
                    text=_text(kind, row, report.reference),
                    url=reverse(link, args=[report.reference]),
                    is_new=when > since,
                )
            )
    items += _extras(user, since)
    items.sort(key=lambda item: item.when, reverse=True)
    return items[:limit]


def mark_all_read(user):
    now = timezone.now()
    NotificationCursor.objects.update_or_create(user=user, defaults={"last_read_at": now})
    user._feedback_last_read = now
