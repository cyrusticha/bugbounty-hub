"""Phase 2 feedback data (owner decision D8: three additive tables).

* NotificationCursor: when the user last marked notifications read. The
  notifications themselves are computed from existing report history, so
  nothing in reports/ writes here.
* ReasonTemplate: an organization's editable starting points for decision
  reasons. Platform starters live in feedback/coaching.py, not in rows.
* ThankYouNote: an optional, private note on an Accepted or Resolved report.
  Never counted, totalled or shown in any statistic.
* ReminderPreference (Phase 3): optional practice reminders, off by default.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from reports.models import ReportStatus

# Outcomes an organization may explain with a coaching template.
COACHING_STATUSES = (
    ReportStatus.NEEDS_INFO,
    ReportStatus.DUPLICATE,
    ReportStatus.REJECTED,
    ReportStatus.OUT_OF_SCOPE,
    ReportStatus.NOT_REPRODUCIBLE,
    ReportStatus.INFORMATIONAL,
)
COACHING_CHOICES = [(status.value, status.label) for status in COACHING_STATUSES]


class NotificationCursor(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="notification_cursor"
    )
    last_read_at = models.DateTimeField()

    def __str__(self):
        return f"Notifications read by {self.user_id} at {self.last_read_at:%Y-%m-%d %H:%M}"


class ReasonTemplate(models.Model):
    MAX_PER_ORGANIZATION = 50

    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT, related_name="reason_templates"
    )
    status = models.CharField(max_length=20, choices=COACHING_CHOICES)
    title = models.CharField(max_length=80)
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("status", "title")
        constraints = [
            models.UniqueConstraint(fields=("organization", "title"), name="feedback_template_unique_title"),
            models.CheckConstraint(
                condition=Q(status__in=[value for value, _ in COACHING_CHOICES]),
                name="feedback_template_status_valid",
            ),
            models.CheckConstraint(condition=~Q(title=""), name="feedback_template_title_not_empty"),
            models.CheckConstraint(condition=~Q(body=""), name="feedback_template_body_not_empty"),
        ]

    def __str__(self):
        return self.title


class ThankYouNote(models.Model):
    MAX_LENGTH = 500

    report = models.OneToOneField("reports.Report", on_delete=models.PROTECT, related_name="thank_you")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    body = models.TextField(max_length=MAX_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(body=""), name="feedback_thanks_body_not_empty"),
        ]

    def __str__(self):
        return f"Thank-you note on report {self.report_id}"


class ReminderPreference(models.Model):
    """Optional practice reminders (feature F25, Phase 3). Off unless the user
    switches them on; a row exists only once the user saves a choice. The
    reminder itself is computed, never stored or sent anywhere."""

    INTERVALS = ((7, "Once a week"), (14, "Every two weeks"), (30, "Once a month"))

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reminder_preference"
    )
    enabled = models.BooleanField(default=False)
    interval_days = models.PositiveSmallIntegerField(choices=INTERVALS, default=7)
    # Reminders count from here (or from the last practice, whichever is later).
    starts_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(interval_days__in=[7, 14, 30]), name="feedback_reminder_interval_valid"
            ),
        ]

    def __str__(self):
        return f"Practice reminders of user {self.user_id}"
