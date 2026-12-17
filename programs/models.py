from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Cast

from organizations.models import organization_name_key

from .money import MAX_MINOR, MINOR_PER_UNIT

LONG_TEXT = 10_000

# Approved wording (decision D9). Pre-filled on every new program and editable.
DEFAULT_DISCLOSURE_POLICY = (
    "Coordinated disclosure. Do not disclose any vulnerability you find, publicly or to any "
    "third party, without our written consent. We aim to resolve valid issues within 90 days "
    "of receiving the report. Test only the assets listed as in scope, and stop testing and "
    "report as soon as you confirm a vulnerability."
)
SAFE_HARBOR_WARNING = (
    "This text is not legal advice. Have it reviewed for your jurisdiction before relying on it."
)


class Currency(models.TextChoices):
    USD = "USD", "US dollar (USD)"
    EUR = "EUR", "Euro (EUR)"
    XAF = "XAF", "Central African CFA franc (XAF)"


class Severity(models.TextChoices):
    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"
    CRITICAL = "critical", "Critical"


class ProgramStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    PAUSED = "paused", "Paused"
    CLOSED = "closed", "Closed"


class ProgramType(models.TextChoices):
    PUBLIC_BOUNTY = "public_bounty", "Public bug bounty"


class AssetType(models.TextChoices):
    DOMAIN = "domain", "Domain"
    WILDCARD = "wildcard", "Wildcard domain"
    URL = "url", "URL"
    IP_RANGE = "ip_range", "IP range"
    API = "api", "API"
    MOBILE_APP = "mobile_app", "Mobile app"
    SOURCE_CODE = "source_code", "Source code"
    OTHER = "other", "Other"


def _in_choices(field, choices):
    return Q(**{f"{field}__in": [value for value, _ in choices.choices]})


class VulnerabilityCategory(models.Model):
    """The 20 categories from Revision 4 section 1.9, loaded by migration 0002.

    Read-only until the administrator area (Stage 8). Reports link to them in Stage 4.
    """

    name = models.CharField(max_length=100)
    # Same Unicode caseless key as organization names: unique regardless of capitalisation.
    name_key = models.TextField(editable=False)
    group = models.CharField(max_length=50)
    cwe_ids = models.CharField("CWE IDs", max_length=100, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "vulnerability categories"
        constraints = [
            models.UniqueConstraint(fields=["name_key"], name="programs_category_name_key_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="programs_category_name_not_empty"),
            models.CheckConstraint(condition=~Q(name_key=""), name="programs_category_name_key_not_empty"),
            models.CheckConstraint(condition=~Q(group=""), name="programs_category_group_not_empty"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.name_key = organization_name_key(self.name)
        super().save(*args, **kwargs)


PUBLICATION_PERMANENT = "Published programs cannot return to Draft or change their publication date."
PUBLISHED_PROGRAM_NO_DELETE = "Programs that have been published cannot be deleted."
ASSET_PROGRAM_FIXED = "Scope assets cannot be moved to another program."


class ProtectedRecordError(Exception):
    """Base for changes the application refuses because a permanent rule forbids
    them. The SQLite triggers in migration 0003 refuse the same changes made
    outside the application. Services turn these into form errors."""


class ProgramProtectedError(ProtectedRecordError):
    """A published program returning to Draft, losing or changing its publication
    date, or being deleted (fix F2 and F3)."""


def _breaks_publication(stored_published_at, new_status, new_published_at):
    return stored_published_at is not None and (
        new_published_at != stored_published_at or new_status == ProgramStatus.DRAFT
    )


class ProgramQuerySet(models.QuerySet):
    """Bulk operations cannot get around publication permanence.

    bulk_update() runs through update() with one expression per row, so this
    check covers it too: each already-published row's new value is compared
    with its stored one inside the database.
    """

    def update(self, **kwargs):
        published = self.filter(published_at__isnull=False)
        if (
            "published_at" in kwargs
            and published.exclude(published_at=_expression(kwargs["published_at"])).exists()
        ):
            raise ProgramProtectedError(PUBLICATION_PERMANENT)
        if "status" in kwargs:
            new_status = published.annotate(_new_status=_expression(kwargs["status"], models.CharField()))
            if new_status.filter(_new_status=ProgramStatus.DRAFT).exists():
                raise ProgramProtectedError(PUBLICATION_PERMANENT)
        return super().update(**kwargs)

    def delete(self):
        if self.filter(published_at__isnull=False).exists():
            raise ProgramProtectedError(PUBLISHED_PROGRAM_NO_DELETE)
        return super().delete()


def _expression(value, output_field=None):
    """A plain value as a SQL value; an expression (F, Case) as it is."""
    if hasattr(value, "resolve_expression"):
        return value
    return models.Value(value, output_field=output_field) if output_field else value


class Program(models.Model):
    """A bug bounty program owned by one organization.

    Status, slug, publication and revision fields are never form fields: they
    change only through programs.services.
    """

    Status = ProgramStatus
    ProgramType = ProgramType

    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT, related_name="programs"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=120)
    # From the title; regenerated on title change while Draft, fixed from first publish (D2).
    slug = models.SlugField(max_length=140, unique=True, editable=False)
    summary = models.CharField(max_length=300)
    description = models.TextField(max_length=LONG_TEXT)
    program_type = models.CharField(
        max_length=30, choices=ProgramType.choices, default=ProgramType.PUBLIC_BOUNTY, editable=False
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, editable=False)
    # Set by administrators in Stage 8; no screen and no effect before then.
    is_suspended = models.BooleanField(default=False, editable=False)
    suspended_reason = models.TextField(blank=True, editable=False)
    # Required before publishing (decision 17); may be empty while Draft.
    exclusions = models.TextField(max_length=LONG_TEXT, blank=True)
    testing_rules = models.TextField(max_length=LONG_TEXT, blank=True)
    disclosure_policy = models.TextField(max_length=LONG_TEXT, blank=True, default=DEFAULT_DISCLOSURE_POLICY)
    eligibility = models.TextField(max_length=LONG_TEXT, blank=True)
    safe_harbor = models.TextField(max_length=LONG_TEXT, blank=True)
    reward_terms = models.TextField(max_length=LONG_TEXT, blank=True)
    reward_currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.USD)
    current_revision = models.PositiveIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = ProgramQuerySet.as_manager()

    TEXT_FIELDS = (
        "title",
        "summary",
        "description",
        "exclusions",
        "testing_rules",
        "disclosure_policy",
        "eligibility",
        "safe_harbor",
        "reward_terms",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=~Q(slug=""), name="programs_program_slug_not_empty"),
            models.CheckConstraint(condition=~Q(title=""), name="programs_program_title_not_empty"),
            models.CheckConstraint(condition=~Q(summary=""), name="programs_program_summary_not_empty"),
            models.CheckConstraint(
                condition=~Q(description=""), name="programs_program_description_not_empty"
            ),
            models.CheckConstraint(
                condition=_in_choices("status", ProgramStatus), name="programs_program_status_valid"
            ),
            models.CheckConstraint(
                condition=_in_choices("program_type", ProgramType), name="programs_program_type_valid"
            ),
            models.CheckConstraint(
                condition=_in_choices("reward_currency", Currency), name="programs_program_currency_valid"
            ),
            # Nothing returns to Draft, so Draft means "never published".
            models.CheckConstraint(
                condition=(Q(status="draft") & Q(published_at__isnull=True))
                | (~Q(status="draft") & Q(published_at__isnull=False)),
                name="programs_program_draft_iff_unpublished",
            ),
            models.CheckConstraint(
                condition=(Q(status="draft") & Q(current_revision=0))
                | (~Q(status="draft") & Q(current_revision__gte=1)),
                name="programs_program_revision_matches_status",
            ),
            # The text part of the publish checklist; the in-scope asset rule
            # spans two tables and is enforced by the services.
            models.CheckConstraint(
                condition=~Q(status="published")
                | (~Q(exclusions="") & ~Q(testing_rules="") & ~Q(disclosure_policy="")),
                name="programs_program_published_has_rules",
            ),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        # Checked against the stored row: once published, never Draft again and
        # the original publication date is kept (fix F2).
        if self.pk:
            stored = Program.objects.filter(pk=self.pk).values_list("published_at", flat=True).first()
            if _breaks_publication(stored, self.status, self.published_at):
                raise ProgramProtectedError(PUBLICATION_PERMANENT)
        for field in self.TEXT_FIELDS:
            setattr(self, field, (getattr(self, field) or "").strip())
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if Program.objects.filter(pk=self.pk, published_at__isnull=False).exists():
            raise ProgramProtectedError(PUBLISHED_PROGRAM_NO_DELETE)
        return super().delete(*args, **kwargs)

    @property
    def is_draft(self):
        return self.status == self.Status.DRAFT


RETIRED_ASSET_FROZEN = "Retired scope assets cannot be changed or deleted."
PUBLISHED_ASSET_NO_DELETE = "Assets of published programs cannot be deleted; retire them instead."


class ScopeAssetProtectedError(ProtectedRecordError):
    """Raised when code tries to change or delete a retired asset, or delete an
    asset of a published program (decisions D14 and D15). The database triggers
    in migration 0003 refuse the same changes made outside the application."""


class ScopeAssetQuerySet(models.QuerySet):
    """Bulk operations cannot get around the per-asset rules."""

    def update(self, **kwargs):
        if self.filter(is_retired=True).exists():
            raise ScopeAssetProtectedError(RETIRED_ASSET_FROZEN)
        program_key = "program" if "program" in kwargs else "program_id" if "program_id" in kwargs else None
        if program_key is not None:
            target = kwargs[program_key]
            target_id = getattr(target, "pk", target)
            if self.exclude(program_id=target_id).exists():
                raise ScopeAssetProtectedError(ASSET_PROGRAM_FIXED)
        return super().update(**kwargs)

    def delete(self):
        if self.filter(is_retired=True).exists():
            raise ScopeAssetProtectedError(RETIRED_ASSET_FROZEN)
        if self.filter(program__published_at__isnull=False).exists():
            raise ScopeAssetProtectedError(PUBLISHED_ASSET_NO_DELETE)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        pks = [obj.pk for obj in objs]
        if self.model.objects.filter(pk__in=pks, is_retired=True).exists():
            raise ScopeAssetProtectedError(RETIRED_ASSET_FROZEN)
        if {"program", "program_id"} & set(fields):
            stored = dict(self.model.objects.filter(pk__in=pks).values_list("pk", "program_id"))
            if any(stored.get(obj.pk) != obj.program_id for obj in objs):
                raise ScopeAssetProtectedError(ASSET_PROGRAM_FIXED)
        return super().bulk_update(objs, fields, batch_size=batch_size)


class ScopeAsset(models.Model):
    AssetType = AssetType

    program = models.ForeignKey(Program, on_delete=models.PROTECT, related_name="assets")
    asset_type = models.CharField(max_length=20, choices=AssetType.choices)
    identifier = models.CharField(max_length=255, help_text="For example *.shop.example")
    in_scope = models.BooleanField(
        default=True, help_text="Untick to list this asset as an explicit exclusion."
    )
    notes = models.TextField(max_length=1000, blank=True)
    # Retiring is offered from publication (Stage 2b-2) and is permanent (D14).
    is_retired = models.BooleanField(default=False, editable=False)
    retired_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopeAssetQuerySet.as_manager()

    class Meta:
        ordering = ["-in_scope", "created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=_in_choices("asset_type", AssetType), name="programs_asset_type_valid"
            ),
            models.CheckConstraint(condition=~Q(identifier=""), name="programs_asset_identifier_not_empty"),
            models.CheckConstraint(
                condition=(Q(is_retired=True) & Q(retired_at__isnull=False))
                | (Q(is_retired=False) & Q(retired_at__isnull=True)),
                name="programs_asset_retired_iff_date",
            ),
            # D3: unique among active assets, so a retired identifier can be added again.
            models.UniqueConstraint(
                fields=["program", "identifier"],
                condition=Q(is_retired=False),
                name="programs_asset_identifier_unique_active",
                violation_error_message="This program already has an active asset with this identifier.",
            ),
        ]

    def __str__(self):
        return self.identifier

    def save(self, *args, **kwargs):
        # Checked against the stored row, not this in-memory copy.
        if self.pk:
            stored = ScopeAsset.objects.filter(pk=self.pk).values("is_retired", "program_id").first()
            if stored and stored["is_retired"]:
                raise ScopeAssetProtectedError(RETIRED_ASSET_FROZEN)
            if stored and stored["program_id"] != self.program_id:
                raise ScopeAssetProtectedError(ASSET_PROGRAM_FIXED)
        self.identifier = (self.identifier or "").strip()
        self.notes = (self.notes or "").strip()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        stored = ScopeAsset.objects.filter(pk=self.pk)
        if stored.filter(is_retired=True).exists():
            raise ScopeAssetProtectedError(RETIRED_ASSET_FROZEN)
        if stored.filter(program__published_at__isnull=False).exists():
            raise ScopeAssetProtectedError(PUBLISHED_ASSET_NO_DELETE)
        return super().delete(*args, **kwargs)


def _whole_number(field):
    """Stored value is a genuine integer: SQLite would otherwise keep 12.5 or text."""
    return Q(**{field: Cast(field, models.BigIntegerField())})


def _multiple_of_100(field):
    """Integer division only: exact on SQLite and PostgreSQL, no custom functions."""
    return Q(**{field: F(field) / MINOR_PER_UNIT * MINOR_PER_UNIT})


class RewardTier(models.Model):
    """Optional reward range for one severity (decision 6).

    Amounts are whole numbers of hundredths for every currency (D6, option A).
    The currency is copied from the program so the database can check XAF
    amounts on this row; the services keep the copy equal to the program's.
    """

    program = models.ForeignKey(Program, on_delete=models.PROTECT, related_name="reward_tiers")
    severity = models.CharField(max_length=10, choices=Severity.choices)
    currency = models.CharField(max_length=3, choices=Currency.choices)
    min_amount_minor = models.BigIntegerField()
    max_amount_minor = models.BigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["program", "severity"], name="programs_tier_one_per_severity"),
            models.CheckConstraint(
                condition=_in_choices("severity", Severity), name="programs_tier_severity_valid"
            ),
            models.CheckConstraint(
                condition=_in_choices("currency", Currency), name="programs_tier_currency_valid"
            ),
            models.CheckConstraint(
                condition=_whole_number("min_amount_minor") & _whole_number("max_amount_minor"),
                name="programs_tier_amounts_integer",
            ),
            models.CheckConstraint(
                condition=Q(min_amount_minor__gte=0) & Q(max_amount_minor__lte=MAX_MINOR),
                name="programs_tier_amounts_in_range",
            ),
            models.CheckConstraint(
                condition=Q(min_amount_minor__lte=F("max_amount_minor")), name="programs_tier_min_le_max"
            ),
            models.CheckConstraint(
                condition=~Q(currency="XAF")
                | (_multiple_of_100("min_amount_minor") & _multiple_of_100("max_amount_minor")),
                name="programs_tier_xaf_whole_units",
            ),
        ]

    SEVERITY_ORDER = [value for value, _ in Severity.choices]

    def __str__(self):
        return f"{self.get_severity_display()} reward"


REVISION_IMMUTABLE = "Program revisions cannot be changed or deleted."


class ProgramRevisionImmutableError(ProtectedRecordError):
    """Raised when code tries to change or delete a program revision (D12)."""


class ProgramRevisionQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ProgramRevisionImmutableError(REVISION_IMMUTABLE)

    def delete(self):
        raise ProgramRevisionImmutableError(REVISION_IMMUTABLE)

    def bulk_update(self, objs, fields, batch_size=None):
        raise ProgramRevisionImmutableError(REVISION_IMMUTABLE)

    def update_or_create(self, defaults=None, create_defaults=None, **kwargs):
        raise ProgramRevisionImmutableError(REVISION_IMMUTABLE)


class ProgramRevision(models.Model):
    """A frozen copy of everything researchers rely on (FR-PROG-15, D13).

    Created only by programs.services.record_revision. Never changed or deleted:
    the model, its querysets, the read-only admin and SQLite triggers (migration
    0004) all refuse it (D12).
    """

    program = models.ForeignKey(Program, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    snapshot = models.JSONField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ProgramRevisionQuerySet.as_manager()

    class Meta:
        ordering = ["program", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["program", "number"], name="programs_revision_number_unique"),
            models.CheckConstraint(condition=Q(number__gte=1), name="programs_revision_number_positive"),
        ]

    def __str__(self):
        return f"{self.program} revision {self.number}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ProgramRevisionImmutableError(REVISION_IMMUTABLE)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProgramRevisionImmutableError(REVISION_IMMUTABLE)
