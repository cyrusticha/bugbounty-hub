"""Researcher Journey data (owner decision D2, approved schema: two tables only).

Practice content (chapters, cases, questions, milestones) lives in reviewed
files under journey/content/, never in the database. These two tables hold
only what belongs to one user and changes while the site runs:

* JourneyProgress: one row per user per case *version*. Completing a newer
  version adds a row and never changes an older one, so content changes
  cannot invalidate earlier completions (condition C1). Once completed_at is
  set, journey.services never writes to the row again.
* JourneyPreference: at most one row per user, created only when the user
  changes a default (condition C2: hidden, celebration, pinned only).

Milestones are not stored: they are worked out from completions and the
locked requirements in the content files (condition C3).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class JourneyProgress(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="journey_progress"
    )
    case_key = models.CharField(max_length=100, help_text="Stable case key from the content files.")
    content_version = models.PositiveIntegerField(help_text="The case version this row belongs to.")
    answer_checks = models.PositiveIntegerField(
        default=0, help_text="Learning statistic only; never used to limit anything."
    )
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "journey progress"
        verbose_name_plural = "journey progress"
        ordering = ["user_id", "case_key", "content_version"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "case_key", "content_version"], name="journey_progress_one_row_per_version"
            ),
            models.CheckConstraint(condition=~Q(case_key=""), name="journey_progress_case_key_not_empty"),
            models.CheckConstraint(
                condition=Q(content_version__gte=1), name="journey_progress_version_positive"
            ),
        ]

    def __str__(self):
        return f"{self.case_key} v{self.content_version}"


class Celebration(models.TextChoices):
    OFF = "off", "Off: text only"
    REDUCED = "reduced", "Reduced: no motion"
    FULL = "full", "Full: a short stamp animation"


class JourneyPreference(models.Model):
    MAX_PINNED = 3

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="journey_preference"
    )
    hidden = models.BooleanField(default=False)
    celebration = models.CharField(max_length=10, choices=Celebration.choices, default=Celebration.FULL)
    pinned = models.JSONField(default=list, blank=True, help_text="Up to three milestone keys.")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(celebration__in=Celebration.values), name="journey_preference_celebration_valid"
            ),
        ]

    def __str__(self):
        return f"Journey preferences of user {self.user_id}"
