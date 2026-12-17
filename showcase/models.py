"""Phase 3 showcase and recognition data (owner decision D11: three additive tables).

* ShowcaseProfile: one researcher's opt-in public page. Created only when
  the researcher saves showcase settings. Private until `published` is set
  with recorded consent; unpublishing rotates the token so an old link dies.
* RecognitionAward: an administrator-curated recognition from the reviewed
  catalogue (showcase/catalogue.py). Shown publicly only if the researcher
  selects it for a published showcase.
* RecognitionNomination: an organisation owner's private suggestion. Its
  reason is seen only by that organisation and administrators.
"""

import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q


def new_token():
    return secrets.token_urlsafe(18)


class ShowcaseProfile(models.Model):
    MAX_ITEMS = 6

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="showcase_profile"
    )
    published = models.BooleanField(default=False)
    token = models.CharField(max_length=40, unique=True, default=new_token)
    public_name = models.CharField(max_length=60)
    milestones = models.JSONField(default=list, blank=True, help_text="Selected practice milestone keys.")
    recognitions = models.JSONField(default=list, blank=True, help_text="Selected recognition keys.")
    consented_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(public_name=""), name="showcase_profile_name_not_empty"),
            models.CheckConstraint(
                condition=Q(published=False) | Q(consented_at__isnull=False),
                name="showcase_profile_published_needs_consent",
            ),
        ]

    def __str__(self):
        return f"Showcase of user {self.user_id}"


class RecognitionNomination(models.Model):
    MAX_REASON = 500

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for review"
        AWARDED = "awarded", "Awarded"
        DECLINED = "declined", "Declined"

    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT, related_name="recognition_nominations"
    )
    nominated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    researcher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="recognition_nominations"
    )
    report = models.ForeignKey("reports.Report", on_delete=models.PROTECT, related_name="+")
    key = models.CharField(max_length=40)
    reason = models.TextField(max_length=MAX_REASON)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "researcher", "key"),
                condition=Q(status="pending"),
                name="showcase_nomination_one_pending",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["pending", "awarded", "declined"]),
                name="showcase_nomination_status_valid",
            ),
            models.CheckConstraint(condition=~Q(reason=""), name="showcase_nomination_reason_not_empty"),
        ]

    def __str__(self):
        return f"Nomination {self.pk} ({self.key})"

    @property
    def title(self):
        from .catalogue import get

        recognition = get(self.key)
        return recognition.title if recognition else self.key


class RecognitionAward(models.Model):
    MAX_CITATION = 300

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="recognitions")
    key = models.CharField(max_length=40)
    citation = models.CharField(max_length=MAX_CITATION)
    awarded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    awarded_at = models.DateTimeField(auto_now_add=True)
    nomination = models.OneToOneField(
        RecognitionNomination, on_delete=models.PROTECT, null=True, blank=True, related_name="award"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-awarded_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("user", "key"), condition=Q(revoked_at__isnull=True), name="showcase_award_one_active"
            ),
            models.CheckConstraint(condition=~Q(citation=""), name="showcase_award_citation_not_empty"),
        ]

    def __str__(self):
        return f"{self.key} for user {self.user_id}"

    @property
    def is_active(self):
        return self.revoked_at is None

    @property
    def title(self):
        from .catalogue import get

        recognition = get(self.key)
        return recognition.title if recognition else self.key
