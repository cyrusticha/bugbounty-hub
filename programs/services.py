"""Every change to a program goes through these functions.

Each one checks who is acting and that the program belongs to their
organization, then re-reads the program inside one database transaction,
validates, saves, and records the revision and audit entries.

Program lifecycle (Stage 2 decision 1): Draft -> Published (publish checklist),
Published <-> Paused (resuming re-checks), Published/Paused -> Closed. Closed is
final and read-only; nothing returns to Draft.

Revisions (FR-PROG-15, D13): every change researchers rely on, made to a
Published or Paused program, ends with record_revision() in the same
transaction. Title, summary and description are not part of revisions.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify

from audit.services import record_event
from core.permissions import is_platform_admin, owned_organization, user_organization_ids
from organizations.models import organization_name_key

from .models import (
    Currency,
    Program,
    ProgramRevision,
    ProgramStatus,
    ProtectedRecordError,
    RewardTier,
    ScopeAsset,
    Severity,
    VulnerabilityCategory,
)
from .money import check_minor

DRAFT_ONLY = "Only draft programs can be deleted."
CLOSED_READ_ONLY = "Closed programs are read-only."
STALE = "This program changed since you opened the page. Reload it and try again."
SAVE_FAILED = "The change could not be saved. Please check the details and try again."
RETIRED_IN_DRAFT = "This program has retired assets, which are permanent, so it cannot be deleted."
DUPLICATE_IDENTIFIER = "This program already has an active asset with this identifier."
ASSET_DELETE_PUBLISHED = "Assets of published programs cannot be deleted; retire them instead."
RETIRE_DRAFT = "Draft programs delete assets instead of retiring them."
BREAKS_CHECKLIST = "A published program must keep this. Pause the program first to make this change."
DETAIL_FIELDS = ("title", "summary", "description")
RULE_FIELDS = ("exclusions", "testing_rules", "disclosure_policy", "eligibility", "safe_harbor")
REQUIRED_RULE_FIELDS = ("exclusions", "testing_rules", "disclosure_policy")
ASSET_FIELDS = ("asset_type", "identifier", "in_scope", "notes")

# Allowed status changes (Stage 2 decision 1). Draft -> Published is publish().
TRANSITIONS = {
    ProgramStatus.PUBLISHED: {ProgramStatus.PAUSED, ProgramStatus.CLOSED},
    ProgramStatus.PAUSED: {ProgramStatus.PUBLISHED, ProgramStatus.CLOSED},
}


# --- helpers -----------------------------------------------------------------


def unique_slug(title, exclude_pk=None):
    """A slug from the title, with -2, -3... added when it is already taken."""
    base = slugify(title)[:120].strip("-") or "program"
    others = Program.objects.all()
    if exclude_pk is not None:
        others = others.exclude(pk=exclude_pk)
    candidate, number = base, 1
    while others.filter(slug=candidate).exists():
        number += 1
        candidate = f"{base}-{number}"
    return candidate


def asset_is_referenced(asset):
    """Whether any report (draft or submitted) refers to this asset.

    Revision 4 FR-PROG-14 (decision D4): once referenced, the asset's type and
    identifier are locked and it cannot be deleted; it can still be retired.
    """
    from reports.models import Report  # reports depends on programs, not the reverse

    return Report.objects.filter(asset_id=asset.pk).exists()


def publish_checklist(program):
    """What is still missing before the program may be published (decision 17).

    Returns a list of (key, message); empty means the program may be published.
    """
    missing = []
    if not program.assets.filter(is_retired=False, in_scope=True).exists():
        missing.append(("scope", "Add at least one in-scope asset."))
    labels = {
        "exclusions": "exclusions",
        "testing_rules": "testing rules",
        "disclosure_policy": "disclosure policy",
    }
    for field in REQUIRED_RULE_FIELDS:
        if not getattr(program, field).strip():
            missing.append((field, f"Fill in the {labels[field]}."))
    return missing


def revision_snapshot(program):
    """Everything FR-PROG-15 lists, and nothing else (D13)."""
    order = RewardTier.SEVERITY_ORDER
    tiers = sorted(program.reward_tiers.all(), key=lambda tier: order.index(tier.severity))
    return {
        "exclusions": program.exclusions,
        "testing_rules": program.testing_rules,
        "disclosure_policy": program.disclosure_policy,
        "eligibility": program.eligibility,
        "safe_harbor": program.safe_harbor,
        "reward_currency": program.reward_currency,
        "reward_terms": program.reward_terms,
        "reward_tiers": [
            {
                "severity": t.severity,
                "min_amount_minor": t.min_amount_minor,
                "max_amount_minor": t.max_amount_minor,
            }
            for t in tiers
        ],
        "assets": [
            {
                "id": a.pk,
                "asset_type": a.asset_type,
                "identifier": a.identifier,
                "in_scope": a.in_scope,
                "notes": a.notes,
                "is_retired": a.is_retired,
            }
            for a in program.assets.order_by("id")
        ],
    }


def record_revision(program, actor, *, first=False):
    """Save revision N+1 if the snapshot differs from the latest one.

    Called inside the caller's transaction, after the change is saved. Drafts
    have no revisions; `first` is used by publish() to create revision 1.
    Returns the new revision, or None if nothing researchers rely on changed.
    """
    if program.is_draft and not first:
        return None
    snapshot = revision_snapshot(program)
    latest = program.revisions.order_by("-number").first()
    if latest is not None and latest.snapshot == snapshot:
        return None
    number = (latest.number if latest else 0) + 1
    revision = ProgramRevision.objects.create(
        program=program, number=number, snapshot=snapshot, created_by=actor
    )
    program.current_revision = number
    if not first:
        program.save(update_fields=["current_revision", "updated_at"])
    return revision


def _check_actor(user):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    if is_platform_admin(user):
        raise PermissionDenied("Administrators cannot manage programs.")


def _lock_program(user, program, *, allow_closed=False):
    """Re-read the program inside the caller's transaction (SQLite takes the
    write lock at BEGIN IMMEDIATE), then check ownership and that it may change."""
    current = Program.objects.select_for_update().get(pk=program.pk)
    if current.organization_id not in user_organization_ids(user):
        raise PermissionDenied
    if current.status == ProgramStatus.CLOSED and not allow_closed:
        raise ValidationError(CLOSED_READ_ONLY)
    return current


def _clean(text):
    return (text or "").strip()


def _save(instance):
    instance.full_clean()
    instance.save()


def _atomic(func):
    """Run in one transaction. A database refusal or a permanent-rule refusal
    rolls everything back (audit entries included) and becomes a form error."""

    def wrapper(*args, **kwargs):
        try:
            with transaction.atomic():
                return func(*args, **kwargs)
        except IntegrityError as error:
            raise ValidationError(SAVE_FAILED) from error
        except ProtectedRecordError as error:
            raise ValidationError(str(error)) from error

    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


def _require_checklist_if_published(program):
    """D5: while Published, a change that would break the checklist is refused."""
    if program.status == ProgramStatus.PUBLISHED and publish_checklist(program):
        raise ValidationError(BREAKS_CHECKLIST)


# --- programs ----------------------------------------------------------------


@_atomic
def create_program(user, *, title, summary, description, request=None):
    """Create a Draft program for the user's own organization."""
    _check_actor(user)
    organization = owned_organization(user)
    if organization is None:
        raise PermissionDenied
    program = Program(
        organization=organization,
        created_by=user,
        title=_clean(title),
        summary=_clean(summary),
        description=_clean(description),
    )
    program.slug = unique_slug(program.title)
    _save(program)
    record_event("program.created", actor=user, target=program, summary="Program created", request=request)
    return program


@_atomic
def update_details(user, program, *, title, summary, description):
    """Title, summary and description. Returns (program, changed).

    While Draft, a new title gives a new slug; from first publish the slug is
    fixed (D2). These fields are not part of program revisions (D13).
    """
    _check_actor(user)
    current = _lock_program(user, program)
    values = {"title": _clean(title), "summary": _clean(summary), "description": _clean(description)}
    changed = [field for field, value in values.items() if getattr(current, field) != value]
    if not changed:
        return current, False
    for field in changed:
        setattr(current, field, values[field])
    if "title" in changed and current.is_draft:
        current.slug = unique_slug(current.title, exclude_pk=current.pk)
    _save(current)
    return current, True


@_atomic
def update_rules(user, program, **values):
    """Exclusions, testing rules, disclosure policy, eligibility and safe harbor."""
    _check_actor(user)
    current = _lock_program(user, program)
    unknown = set(values) - set(RULE_FIELDS)
    if unknown:
        raise TypeError(f"Unexpected fields: {sorted(unknown)}")
    changed = [f for f in RULE_FIELDS if f in values and getattr(current, f) != _clean(values[f])]
    if not changed:
        return current, False
    for field in changed:
        setattr(current, field, _clean(values[field]))
    _require_checklist_if_published(current)
    _save(current)
    record_revision(current, user)
    return current, True


@_atomic
def update_rewards(user, program, *, currency, reward_terms, tiers):
    """Replace the reward settings as one set.

    `tiers` maps severity to (min_minor, max_minor) in whole hundredths. A
    severity left out has no tier: tiers are optional (decision 6). Every tier
    takes the program's currency, in this same transaction.
    """
    _check_actor(user)
    current = _lock_program(user, program)
    if currency not in Currency.values:
        raise ValidationError("Choose a supported currency.")
    unknown = set(tiers) - set(Severity.values)
    if unknown:
        raise ValidationError("Unknown severity.")
    errors = {}
    for severity, (low, high) in tiers.items():
        try:
            check_minor(low, currency)
            check_minor(high, currency)
        except ValidationError as error:
            errors[severity] = error.messages
            continue
        if low > high:
            errors[severity] = ["The minimum cannot be more than the maximum."]
    if errors:
        raise ValidationError({f"{severity}_min": messages for severity, messages in errors.items()})

    existing = {tier.severity: tier for tier in current.reward_tiers.all()}
    wanted = {severity: (low, high, currency) for severity, (low, high) in tiers.items()}
    stored = {s: (t.min_amount_minor, t.max_amount_minor, t.currency) for s, t in existing.items()}
    terms = _clean(reward_terms)
    if wanted == stored and current.reward_currency == currency and current.reward_terms == terms:
        return current, False

    current.reward_currency = currency
    current.reward_terms = terms
    _save(current)
    for severity, tier in existing.items():
        if severity not in wanted:
            tier.delete()
    for severity, (low, high, tier_currency) in wanted.items():
        tier = existing.get(severity) or RewardTier(program=current, severity=severity)
        tier.currency, tier.min_amount_minor, tier.max_amount_minor = tier_currency, low, high
        _save(tier)
    record_revision(current, user)
    return current, True


@_atomic
def delete_program(user, program, *, request=None):
    """Delete a Draft program with its assets and reward tiers.

    Draft means never published (nothing returns to Draft), so no report or
    revision can depend on it. The audit entry is written before the row goes.
    """
    _check_actor(user)
    current = _lock_program(user, program)
    if not current.is_draft:
        raise ValidationError(DRAFT_ONLY)
    for asset in current.assets.all():
        if asset_is_referenced(asset):
            raise ValidationError("This program has assets used by reports and cannot be deleted.")
    if current.assets.filter(is_retired=True).exists():
        # Only possible through direct database changes; retired assets are permanent (D14).
        raise ValidationError(RETIRED_IN_DRAFT)
    record_event(
        "program.deleted", actor=user, target=current, summary="Draft program deleted", request=request
    )
    current.reward_tiers.all().delete()
    current.assets.all().delete()
    current.delete()


# --- status ------------------------------------------------------------------


def _check_expected(current, expected_status):
    if expected_status != current.status:
        raise ValidationError(STALE)


@_atomic
def publish(user, program, *, expected_status, request=None):
    """Draft -> Published. Needs the full checklist; creates revision 1, sets
    the publication date once and fixes the slug (D2)."""
    _check_actor(user)
    current = _lock_program(user, program)
    _check_expected(current, expected_status)
    if not current.is_draft:
        raise ValidationError("Only draft programs can be published.")
    missing = publish_checklist(current)
    if missing:
        raise ValidationError([message for _, message in missing])
    record_revision(current, user, first=True)
    current.status = ProgramStatus.PUBLISHED
    current.published_at = timezone.now()
    _save(current)
    record_event(
        "program.published",
        actor=user,
        target=current,
        summary="Program published (revision 1)",
        request=request,
    )
    return current


@_atomic
def change_status(user, program, *, new_status, expected_status, request=None):
    """Pause, resume or close a published program. Resuming re-checks the
    publish checklist (D5). Closing is final."""
    _check_actor(user)
    current = _lock_program(user, program)
    _check_expected(current, expected_status)
    if new_status not in TRANSITIONS.get(current.status, set()):
        raise ValidationError("That status change is not allowed.")
    if new_status == ProgramStatus.PUBLISHED:
        missing = publish_checklist(current)
        if missing:
            raise ValidationError([message for _, message in missing])
    old = current.get_status_display()
    current.status = new_status
    _save(current)
    record_event(
        "program.status_changed",
        actor=user,
        target=current,
        summary=f"Program status changed from {old} to {current.get_status_display()}",
        request=request,
    )
    return current


# --- scope assets ------------------------------------------------------------


def _check_identifier_free(program, identifier, exclude_pk=None):
    others = program.assets.filter(identifier=identifier, is_retired=False)
    if exclude_pk is not None:
        others = others.exclude(pk=exclude_pk)
    if others.exists():
        raise ValidationError({"identifier": DUPLICATE_IDENTIFIER})


def _lock_asset(user, asset):
    program = _lock_program(user, asset.program)
    current = ScopeAsset.objects.select_for_update().get(pk=asset.pk, program=program)
    if current.is_retired:
        raise ValidationError("Retired assets cannot be changed.")
    return program, current


@_atomic
def add_asset(user, program, *, asset_type, identifier, in_scope, notes=""):
    _check_actor(user)
    current = _lock_program(user, program)
    asset = ScopeAsset(
        program=current,
        asset_type=asset_type,
        identifier=_clean(identifier),
        in_scope=bool(in_scope),
        notes=_clean(notes),
    )
    _check_identifier_free(current, asset.identifier)
    _save(asset)
    record_revision(current, user)
    return asset


@_atomic
def update_asset(user, asset, *, asset_type, identifier, in_scope, notes=""):
    """Returns (asset, changed). Type and identifier lock once a report uses the asset (D4)."""
    _check_actor(user)
    program, current = _lock_asset(user, asset)
    values = {
        "asset_type": asset_type,
        "identifier": _clean(identifier),
        "in_scope": bool(in_scope),
        "notes": _clean(notes),
    }
    changed = [field for field, value in values.items() if getattr(current, field) != value]
    if not changed:
        return current, False
    if asset_is_referenced(current) and {"asset_type", "identifier"} & set(changed):
        raise ValidationError("This asset is used by a report: its type and identifier cannot change.")
    if "identifier" in changed:
        _check_identifier_free(program, values["identifier"], exclude_pk=current.pk)
    for field in changed:
        setattr(current, field, values[field])
    _save(current)
    _require_checklist_if_published(program)
    record_revision(program, user)
    return current, True


@_atomic
def delete_asset(user, asset):
    """Only while the program is Draft (never published) and no report uses it (D4)."""
    _check_actor(user)
    program, current = _lock_asset(user, asset)
    if not program.is_draft:
        raise ValidationError(ASSET_DELETE_PUBLISHED)
    if asset_is_referenced(current):
        raise ValidationError("This asset is used by a report and cannot be deleted.")
    current.delete()


@_atomic
def retire_asset(user, asset):
    """Permanently retire an asset of a Published or Paused program (D14).

    It disappears from the report form but stays on old reports and revisions.
    There is no way back: add the identifier again as a new asset instead.
    """
    _check_actor(user)
    program, current = _lock_asset(user, asset)
    if program.is_draft:
        raise ValidationError(RETIRE_DRAFT)
    current.is_retired = True
    current.retired_at = timezone.now()
    _save(current)
    _require_checklist_if_published(program)
    record_revision(program, user)
    return current


# --- administrator actions (FR-PROG-11, FR-ADMIN-03, section 1.9) ---------------


def _check_admin(user):
    if not (user.is_authenticated and user.is_active and is_platform_admin(user)):
        raise PermissionDenied


@_atomic
def suspend_program(admin, program, *, reason, request=None):
    """Hide the program from the directory and its page, and block new reports
    and submissions, until restored. Its owner still sees it, with the reason."""
    _check_admin(admin)
    current = Program.objects.select_for_update().get(pk=program.pk)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason for the suspension."})
    if len(reason) > 2000:
        raise ValidationError({"reason": "Keep the reason under 2,000 characters."})
    if current.is_suspended:
        raise ValidationError("This program is already suspended.")
    current.is_suspended, current.suspended_reason = True, reason
    current.save(update_fields=["is_suspended", "suspended_reason", "updated_at"])
    record_event(
        "program.suspended", actor=admin, target=current, summary="Program suspended", request=request
    )
    return current


@_atomic
def restore_program(admin, program, *, request=None):
    _check_admin(admin)
    current = Program.objects.select_for_update().get(pk=program.pk)
    if not current.is_suspended:
        raise ValidationError("This program is not suspended.")
    current.is_suspended, current.suspended_reason = False, ""
    current.save(update_fields=["is_suspended", "suspended_reason", "updated_at"])
    record_event("program.restored", actor=admin, target=current, summary="Program restored", request=request)
    return current


def category_is_used(category):
    """Whether any report (draft or submitted) uses the category (section 1.9)."""
    from reports.models import Report

    return Report.objects.filter(category_id=category.pk).exists()


LOCKED_CATEGORY_FIELDS = ("name", "group", "cwe_ids")


def _clean_category(values):
    cleaned = {key: (value or "").strip() for key, value in values.items() if key != "sort_order"}
    if "sort_order" in values:
        cleaned["sort_order"] = values["sort_order"]
    return cleaned


@_atomic
def create_category(admin, *, name, group, cwe_ids="", description="", sort_order=0, request=None):
    _check_admin(admin)
    values = _clean_category(
        {
            "name": name,
            "group": group,
            "cwe_ids": cwe_ids,
            "description": description,
            "sort_order": sort_order,
        }
    )
    category = VulnerabilityCategory(**values)
    category.name_key = organization_name_key(category.name)
    if VulnerabilityCategory.objects.filter(name_key=category.name_key).exists():
        raise ValidationError({"name": "A category with this name already exists."})
    _save(category)
    record_event(
        "category.created", actor=admin, target=category, summary="Category created", request=request
    )
    return category


@_atomic
def update_category(admin, category, *, request=None, **values):
    """Unused categories are fully editable. Once a report uses a category its
    name, group and CWE are locked, so old reports keep their meaning."""
    _check_admin(admin)
    current = VulnerabilityCategory.objects.select_for_update().get(pk=category.pk)
    values = _clean_category(values)
    changed = [field for field, value in values.items() if getattr(current, field) != value]
    if not changed:
        return current, False
    if category_is_used(current) and set(changed) & set(LOCKED_CATEGORY_FIELDS):
        raise ValidationError(
            "Reports use this category: its name, group and CWE cannot change. Retire it instead."
        )
    if "name" in changed:
        key = organization_name_key(values["name"])
        if VulnerabilityCategory.objects.filter(name_key=key).exclude(pk=current.pk).exists():
            raise ValidationError({"name": "A category with this name already exists."})
    for field in changed:
        setattr(current, field, values[field])
    _save(current)
    record_event("category.updated", actor=admin, target=current, summary="Category updated", request=request)
    return current, True


@_atomic
def set_category_active(admin, category, *, active, request=None):
    """Retire a category (hidden from new reports, kept on old ones) or bring
    a retired one back."""
    _check_admin(admin)
    current = VulnerabilityCategory.objects.select_for_update().get(pk=category.pk)
    if current.is_active == active:
        raise ValidationError("The category is already " + ("active." if active else "retired."))
    current.is_active = active
    current.save(update_fields=["is_active"])
    action, summary = (
        ("category.reactivated", "Category reactivated")
        if active
        else ("category.retired", "Category retired")
    )
    record_event(action, actor=admin, target=current, summary=summary, request=request)
    return current
