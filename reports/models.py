"""Reports, their history and messages (Revision 4 sections 1.6-1.8, 3.4, 3.5).

Status, final severity, reference, snapshots and timestamps are never form
fields: they change only through reports.services. History rows (status and
severity changes, messages) are append-only, enforced by the model, its
querysets, a read-only admin and SQLite triggers (migration 0002).
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Cast

from programs.models import Currency, Severity
from programs.money import MAX_MINOR


class ReportStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    TRIAGING = "triaging", "Triaging"
    NEEDS_INFO = "needs_info", "Needs information"
    ACCEPTED = "accepted", "Accepted"
    DUPLICATE = "duplicate", "Duplicate"
    REJECTED = "rejected", "Rejected"
    OUT_OF_SCOPE = "out_of_scope", "Out of scope"
    NOT_REPRODUCIBLE = "not_reproducible", "Not reproducible"
    INFORMATIONAL = "informational", "Informational"
    RESOLVED = "resolved", "Resolved"
    CLOSED = "closed", "Closed"


# Final decisions that need a reason (section 1.7).
OUTCOME_STATUSES = frozenset(
    {
        ReportStatus.DUPLICATE,
        ReportStatus.REJECTED,
        ReportStatus.OUT_OF_SCOPE,
        ReportStatus.NOT_REPRODUCIBLE,
        ReportStatus.INFORMATIONAL,
    }
)
# Text fields that must be filled to submit; remediation is optional.
REQUIRED_TEXT_FIELDS = (
    "title",
    "affected_location",
    "summary",
    "steps_to_reproduce",
    "expected_vs_actual",
    "impact",
    "proof_of_concept",
)
CONTENT_FIELDS = (
    "title",
    "asset",
    "affected_location",
    "category",
    "suggested_severity",
    "summary",
    "steps_to_reproduce",
    "expected_vs_actual",
    "impact",
    "proof_of_concept",
    "remediation",
)
LONG_TEXT = 20_000


def _in_choices(field, choices, null=False):
    condition = Q(**{f"{field}__in": choices.values})
    return condition | Q(**{f"{field}__isnull": True}) if null else condition


class HistoryImmutableError(Exception):
    """Raised when code tries to change or delete a history row or message."""


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise HistoryImmutableError("Report history cannot be changed or deleted.")

    def delete(self):
        raise HistoryImmutableError("Report history cannot be changed or deleted.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise HistoryImmutableError("Report history cannot be changed or deleted.")

    def update_or_create(self, defaults=None, create_defaults=None, **kwargs):
        raise HistoryImmutableError("Report history cannot be changed or deleted.")


class AppendOnlyModel(models.Model):
    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise HistoryImmutableError("Report history cannot be changed or deleted.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise HistoryImmutableError("Report history cannot be changed or deleted.")


class ReportQuerySet(models.QuerySet):
    def submitted(self):
        return self.exclude(status=ReportStatus.DRAFT)

    def for_researcher(self, user):
        """FR-REPORT-06: a researcher sees only their own reports and drafts."""
        if not user.is_authenticated:
            return self.none()
        return self.filter(researcher=user)

    def for_organizations(self, organization_ids):
        """An organization sees submitted reports to its programs, never drafts."""
        return self.submitted().filter(program__organization_id__in=organization_ids)


class Report(models.Model):
    Status = ReportStatus

    # NULL, never an empty string, until submission (section 3.4); unique among non-NULL.
    reference = models.CharField(max_length=20, null=True, blank=True, editable=False)  # noqa: DJ001
    program = models.ForeignKey("programs.Program", on_delete=models.PROTECT, related_name="reports")
    researcher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reports")
    status = models.CharField(
        max_length=20, choices=ReportStatus.choices, default=ReportStatus.DRAFT, editable=False
    )

    asset = models.ForeignKey(
        "programs.ScopeAsset", on_delete=models.PROTECT, null=True, blank=True, related_name="reports"
    )
    asset_type_snapshot = models.CharField(max_length=20, blank=True, editable=False)
    asset_identifier_snapshot = models.CharField(max_length=255, blank=True, editable=False)
    asset_notes_snapshot = models.TextField(blank=True, editable=False)
    asset_in_scope_snapshot = models.BooleanField(null=True, editable=False)
    program_revision = models.ForeignKey(
        "programs.ProgramRevision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="reports",
    )
    category = models.ForeignKey(
        "programs.VulnerabilityCategory",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reports",
    )

    title = models.CharField(max_length=200, blank=True)
    affected_location = models.CharField("Affected URL or endpoint", max_length=500, blank=True)
    summary = models.TextField(max_length=LONG_TEXT, blank=True)
    steps_to_reproduce = models.TextField(max_length=LONG_TEXT, blank=True)
    expected_vs_actual = models.TextField("Expected versus actual behavior", max_length=LONG_TEXT, blank=True)
    impact = models.TextField(max_length=LONG_TEXT, blank=True)
    proof_of_concept = models.TextField("Proof of concept (text)", max_length=LONG_TEXT, blank=True)
    remediation = models.TextField("Suggested remediation", max_length=LONG_TEXT, blank=True)
    # NULL means "not chosen yet" (drafts); the check constraints rely on it.
    suggested_severity = models.CharField(max_length=10, choices=Severity.choices, null=True, blank=True)  # noqa: DJ001

    final_severity = models.CharField(  # noqa: DJ001  (NULL until the organization sets it)
        max_length=10, choices=Severity.choices, null=True, blank=True, editable=False
    )
    severity_reason = models.TextField(blank=True, editable=False)
    duplicate_of = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, editable=False, related_name="duplicates"
    )
    rules_acknowledged_at = models.DateTimeField(null=True, blank=True, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(null=True, blank=True, editable=False)
    first_response_at = models.DateTimeField(null=True, blank=True, editable=False)
    triaged_at = models.DateTimeField(null=True, blank=True, editable=False)
    resolved_at = models.DateTimeField(null=True, blank=True, editable=False)
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = ReportQuerySet.as_manager()

    class Meta:
        ordering = ["-submitted_at", "-created_at", "-id"]
        indexes = [
            models.Index(fields=["program", "status"], name="reports_program_status_idx"),
            models.Index(fields=["researcher", "status"], name="reports_researcher_status_idx"),
            models.Index(fields=["submitted_at"], name="reports_submitted_at_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["reference"], condition=Q(reference__isnull=False), name="reports_reference_unique"
            ),
            models.CheckConstraint(
                condition=_in_choices("status", ReportStatus), name="reports_status_valid"
            ),
            models.CheckConstraint(
                condition=_in_choices("suggested_severity", Severity, null=True),
                name="reports_suggested_severity_valid",
            ),
            models.CheckConstraint(
                condition=_in_choices("final_severity", Severity, null=True),
                name="reports_final_severity_valid",
            ),
            # A draft has no reference and no submission time.
            models.CheckConstraint(
                condition=~Q(status=ReportStatus.DRAFT)
                | (Q(reference__isnull=True) & Q(submitted_at__isnull=True)),
                name="reports_draft_unsubmitted",
            ),
            # Every submitted report is complete (section 3.7).
            models.CheckConstraint(
                condition=Q(status=ReportStatus.DRAFT)
                | (
                    Q(reference__isnull=False)
                    & ~Q(reference="")
                    & Q(submitted_at__isnull=False)
                    & Q(rules_acknowledged_at__isnull=False)
                    & Q(program_revision__isnull=False)
                    & Q(asset__isnull=False)
                    & Q(category__isnull=False)
                    & Q(suggested_severity__isnull=False)
                    & Q(asset_in_scope_snapshot=True)
                    & ~Q(asset_identifier_snapshot="")
                    & ~Q(asset_type_snapshot="")
                    & ~Q(title="")
                    & ~Q(affected_location="")
                    & ~Q(summary="")
                    & ~Q(steps_to_reproduce="")
                    & ~Q(expected_vs_actual="")
                    & ~Q(impact="")
                    & ~Q(proof_of_concept="")
                ),
                name="reports_submitted_complete",
            ),
            # A Duplicate always names its original. The link is kept when the
            # report is later Closed, so the researcher still sees the original's
            # reference; any other status has no original.
            models.CheckConstraint(
                condition=(Q(status=ReportStatus.DUPLICATE) & Q(duplicate_of__isnull=False))
                | (Q(status=ReportStatus.CLOSED))
                | (~Q(status=ReportStatus.DUPLICATE) & Q(duplicate_of__isnull=True)),
                name="reports_duplicate_has_original",
            ),
            models.CheckConstraint(
                condition=Q(duplicate_of__isnull=True) | ~Q(duplicate_of=F("id")),
                name="reports_not_duplicate_of_itself",
            ),
        ]

    def __str__(self):
        return self.reference or self.display_title

    def save(self, *args, **kwargs):
        # Stage 0 clarification: an empty reference is always stored as NULL.
        if not self.reference:
            self.reference = None
        super().save(*args, **kwargs)

    @property
    def display_title(self):
        return self.title or "Untitled draft"

    @property
    def is_draft(self):
        return self.status == ReportStatus.DRAFT

    @property
    def is_closed(self):
        return self.status == ReportStatus.CLOSED


class ReportReferenceCounter(models.Model):
    """One row per year; incremented with a single UPDATE inside the submit
    transaction (section 3.4)."""

    year = models.PositiveIntegerField(unique=True)
    last_number = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.year}: {self.last_number}"


class StatusChange(AppendOnlyModel):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="status_changes")
    from_status = models.CharField(max_length=20, choices=ReportStatus.choices)
    to_status = models.CharField(max_length=20, choices=ReportStatus.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=_in_choices("from_status", ReportStatus), name="reports_sc_from_valid"
            ),
            models.CheckConstraint(
                condition=_in_choices("to_status", ReportStatus), name="reports_sc_to_valid"
            ),
            models.CheckConstraint(
                condition=~Q(from_status=F("to_status")), name="reports_sc_changes_status"
            ),
        ]

    def __str__(self):
        return f"{self.report}: {self.from_status} -> {self.to_status}"


class SeverityChange(AppendOnlyModel):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="severity_changes")
    from_severity = models.CharField(max_length=10, choices=Severity.choices, null=True, blank=True)  # noqa: DJ001
    to_severity = models.CharField(max_length=10, choices=Severity.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=_in_choices("from_severity", Severity, null=True), name="reports_sev_from_valid"
            ),
            models.CheckConstraint(
                condition=_in_choices("to_severity", Severity), name="reports_sev_to_valid"
            ),
            models.CheckConstraint(condition=~Q(reason=""), name="reports_sev_reason_required"),
        ]

    def __str__(self):
        return f"{self.report}: {self.from_severity} -> {self.to_severity}"


class Message(AppendOnlyModel):
    class Visibility(models.TextChoices):
        PUBLIC = "public", "Public message"
        INTERNAL = "internal", "Internal note"

    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    body = models.TextField(max_length=5000)
    visibility = models.CharField(max_length=10, choices=Visibility.choices, default=Visibility.PUBLIC)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(condition=~Q(body=""), name="reports_message_body_required"),
            models.CheckConstraint(
                condition=Q(visibility__in=["public", "internal"]), name="reports_message_visibility_valid"
            ),
        ]

    def __str__(self):
        return f"{self.get_visibility_display()} on {self.report}"

    @property
    def is_internal(self):
        return self.visibility == self.Visibility.INTERNAL


class RewardDecision(models.Model):
    """FR-REWARD-01: the organization's reward decision on one report. A record
    only; no money moves. Amounts are whole hundredths, like reward tiers (D6).
    Editable until the report is Closed (trigger in migration 0004)."""

    class Decision(models.TextChoices):
        AWARDED = "awarded", "Awarded"
        NOT_ELIGIBLE = "not_eligible", "Not eligible"

    report = models.OneToOneField(Report, on_delete=models.PROTECT, related_name="reward")
    decision = models.CharField(max_length=20, choices=Decision.choices)
    amount_minor = models.BigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, choices=Currency.choices, blank=True)
    note = models.TextField(max_length=2000, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(decision__in=["awarded", "not_eligible"]), name="reports_reward_decision_valid"
            ),
            models.CheckConstraint(
                condition=(
                    Q(decision="awarded")
                    & Q(amount_minor__gt=0)
                    & Q(amount_minor__lte=MAX_MINOR)
                    & Q(amount_minor=Cast("amount_minor", models.BigIntegerField()))
                    & Q(currency__in=Currency.values)
                )
                | (Q(decision="not_eligible") & Q(amount_minor__isnull=True) & Q(currency="")),
                name="reports_reward_amount_matches_decision",
            ),
            models.CheckConstraint(
                condition=~Q(currency="XAF") | Q(amount_minor=F("amount_minor") / 100 * 100),
                name="reports_reward_xaf_whole_units",
            ),
        ]

    def __str__(self):
        return f"{self.get_decision_display()} on {self.report}"


class Dispute(models.Model):
    """FR-DISPUTE-01/02: a researcher contests an outcome; an administrator
    resolves it, optionally reopening the report to Triaging."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Resolved"

    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="disputes")
    raised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(max_length=5000)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    resolution = models.TextField(max_length=5000, blank=True)
    reopened = models.BooleanField(default=False)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["report"], condition=Q(status="open"), name="reports_one_open_dispute_per_report"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["open", "resolved"]), name="reports_dispute_status_valid"
            ),
            models.CheckConstraint(condition=~Q(reason=""), name="reports_dispute_reason_required"),
            models.CheckConstraint(
                condition=(
                    Q(status="open")
                    & Q(resolution="")
                    & Q(resolved_by__isnull=True)
                    & Q(resolved_at__isnull=True)
                    & Q(reopened=False)
                )
                | (
                    Q(status="resolved")
                    & ~Q(resolution="")
                    & Q(resolved_by__isnull=False)
                    & Q(resolved_at__isnull=False)
                ),
                name="reports_dispute_resolution_complete",
            ),
        ]

    def __str__(self):
        return f"Dispute on {self.report} ({self.get_status_display()})"

    @property
    def is_open(self):
        return self.status == self.Status.OPEN
