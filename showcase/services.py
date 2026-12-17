"""Showcase and recognition services (features F23 and F27, owner decision D11).

Privacy rules, enforced here and tested:

* Nothing is public until the researcher publishes with explicit consent.
* The public page shows only the public name and the items the researcher
  selected, re-checked on every view: a milestone must still be earned (a
  practice reset removes it), the Journey must be on and not hidden, and an
  award must not be revoked. Nothing else about the account is ever shown.
* Unpublishing withdraws consent and rotates the token, so old links die.
* Recognition is curated: organisation owners may nominate, only
  administrators award. Nothing is counted, ranked or compared.

Every write is audited with fixed wording, never user text.
"""

import re
from dataclasses import dataclass, field
from datetime import date

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from audit.services import record_event
from core.permissions import is_platform_admin, owned_organization
from reports.models import ReportStatus

from . import catalogue
from .models import RecognitionAward, RecognitionNomination, ShowcaseProfile, new_token

SAVED = "showcase.saved"
PUBLISHED = "showcase.published"
UNPUBLISHED = "showcase.unpublished"
ERASED = "showcase.erased"
NOMINATED = "recognition.nominated"
AWARDED = "recognition.awarded"
DECLINED = "recognition.declined"
REVOKED = "recognition.revoked"

# A pending nomination queue per organisation is capped to keep it reviewable.
MAX_PENDING_PER_ORGANIZATION = 50
# Public text must never carry a report reference such as BB-2026-00005.
REFERENCE = re.compile(r"\bBB-\d{4}-\d+\b", re.IGNORECASE)


def is_enabled():
    return bool(settings.SHOWCASE_ENABLED)


def can_manage(user):
    """Researcher accounts (organisation owners included), while switched on."""
    return bool(
        is_enabled()
        and user is not None
        and user.is_authenticated
        and user.is_active
        and not is_platform_admin(user)
    )


def _require_manager(user):
    if not can_manage(user):
        raise PermissionDenied


def _require_admin(user):
    if not (is_enabled() and user.is_authenticated and user.is_active and is_platform_admin(user)):
        raise PermissionDenied


def _public_text_problem(value):
    if "@" in value:
        return "Leave out email addresses: this text can be public."
    if REFERENCE.search(value):
        return "Leave out report references: report details are never public."
    return None


# --- the researcher's own showcase -----------------------------------------------


def profile_for(user):
    """The stored profile, or an unsaved private default."""
    return ShowcaseProfile.objects.filter(user=user).first() or ShowcaseProfile(
        user=user, public_name=(user.display_name or "")[:60], token=""
    )


def _journey_on_for(user):
    from journey import services as journey

    return journey.is_enabled() and journey.is_visible(user)


def eligible_milestones(user):
    """Practice milestones the user has earned and may choose to show."""
    if not _journey_on_for(user):
        return []
    from journey import services as journey

    return [state for state in journey.milestone_states(user) if state.earned]


def active_awards(user):
    return [
        award
        for award in RecognitionAward.objects.filter(user=user, revoked_at__isnull=True)
        if catalogue.get(award.key) is not None
    ]


def save_selection(user, *, public_name, milestones, recognitions, request=None):
    """Store what the researcher wants on the page. Changes nothing about
    whether it is published."""
    _require_manager(user)
    public_name = (public_name or "").strip()
    milestones, recognitions = list(dict.fromkeys(milestones)), list(dict.fromkeys(recognitions))
    errors = {}
    if not public_name:
        errors["public_name"] = "Choose the name to show."
    elif len(public_name) > 60:
        errors["public_name"] = "Keep the name under 60 characters."
    elif problem := _public_text_problem(public_name):
        errors["public_name"] = problem
    allowed_milestones = {state.milestone.key for state in eligible_milestones(user)}
    allowed_awards = {award.key for award in active_awards(user)}
    if not set(milestones) <= allowed_milestones:
        errors["milestones"] = "Choose only milestones you have earned."
    elif len(milestones) > ShowcaseProfile.MAX_ITEMS:
        errors["milestones"] = f"Choose up to {ShowcaseProfile.MAX_ITEMS} milestones."
    if not set(recognitions) <= allowed_awards:
        errors["recognitions"] = "Choose only recognitions you currently hold."
    elif len(recognitions) > ShowcaseProfile.MAX_ITEMS:
        errors["recognitions"] = f"Choose up to {ShowcaseProfile.MAX_ITEMS} recognitions."
    if errors:
        raise ValidationError(errors)
    with transaction.atomic():
        profile = ShowcaseProfile.objects.select_for_update().filter(user=user).first() or ShowcaseProfile(
            user=user
        )
        profile.public_name = public_name
        profile.milestones = milestones
        profile.recognitions = recognitions
        profile.save()
        record_event(SAVED, actor=user, target=profile, summary="Showcase selection saved.", request=request)
    return profile


def publish(user, *, consent, request=None):
    _require_manager(user)
    if not consent:
        raise ValidationError({"consent": "Tick the box to confirm you want this page to be public."})
    with transaction.atomic():
        profile = ShowcaseProfile.objects.select_for_update().filter(user=user).first()
        if profile is None:
            raise ValidationError("Save your showcase choices first.")
        if not (profile.milestones or profile.recognitions):
            raise ValidationError("Choose at least one achievement to show before publishing.")
        now = timezone.now()
        profile.published = True
        profile.consented_at = now
        profile.published_at = now
        profile.save()
        record_event(PUBLISHED, actor=user, target=profile, summary="Showcase published.", request=request)
    return profile


def unpublish(user, *, request=None):
    """Withdraw consent immediately. The old link stops working for good."""
    _require_manager(user)
    with transaction.atomic():
        profile = ShowcaseProfile.objects.select_for_update().filter(user=user).first()
        if profile is None or not profile.published:
            return False
        profile.published = False
        profile.consented_at = None
        profile.published_at = None
        profile.token = new_token()
        profile.save()
        record_event(
            UNPUBLISHED, actor=user, target=profile, summary="Showcase unpublished.", request=request
        )
    return True


def erase(user, *, request=None):
    """Delete the researcher's showcase settings (their own choice). Awards
    are kept: they are platform records, shown only if selected again."""
    _require_manager(user)
    deleted, _ = ShowcaseProfile.objects.filter(user=user).delete()
    if deleted:
        record_event(ERASED, actor=user, summary="Showcase settings deleted.", request=request)
    return bool(deleted)


@dataclass
class ShownItem:
    title: str
    text: str
    when: date
    art: str = ""


@dataclass
class Showcase:
    name: str
    milestones: list = field(default_factory=list)
    recognitions: list = field(default_factory=list)

    @property
    def is_empty(self):
        return not (self.milestones or self.recognitions)


def build(profile):
    """Exactly what the public page shows, re-checked now."""
    user = profile.user
    chosen = set(profile.milestones or [])
    milestones = [
        ShownItem(state.milestone.title, state.milestone.description, state.earned_at, state.milestone.art)
        for state in eligible_milestones(user)
        if state.milestone.key in chosen
    ]
    chosen = set(profile.recognitions or [])
    recognitions = []
    for award in active_awards(user):
        if award.key in chosen:
            recognitions.append(ShownItem(catalogue.get(award.key).title, award.citation, award.awarded_at))
    return Showcase(profile.public_name, milestones, recognitions)


def public_showcase(token):
    """The published showcase for this token, or None (shown as 404)."""
    if not is_enabled() or not token:
        return None
    profile = (
        ShowcaseProfile.objects.select_related("user")
        .filter(token=token, published=True, consented_at__isnull=False)
        .first()
    )
    if profile is None or not profile.user.is_active or is_platform_admin(profile.user):
        return None
    return build(profile)


# --- curated recognition ---------------------------------------------------------------


def can_nominate(owner, report):
    """An owner may nominate the researcher of a submitted report to their
    own organisation's program, never themselves."""
    if not (is_enabled() and owner.is_authenticated and not is_platform_admin(owner)):
        return False
    organization = owned_organization(owner)
    return bool(
        organization is not None
        and report.program.organization_id == organization.pk
        and report.status != ReportStatus.DRAFT
        and report.researcher_id != owner.pk
        and report.researcher.is_active
        and not is_platform_admin(report.researcher)
    )


def nominate(owner, report, *, key, reason, request=None):
    if not can_nominate(owner, report):
        raise PermissionDenied
    organization = owned_organization(owner)
    reason = (reason or "").strip()
    recognition = catalogue.get(key)
    errors = {}
    if recognition is None or not recognition.nominable or not recognition.is_open():
        errors["key"] = "Choose one of the listed recognitions."
    if not reason:
        errors["reason"] = "Say briefly what the researcher did well."
    elif len(reason) > RecognitionNomination.MAX_REASON:
        errors["reason"] = f"Keep the reason under {RecognitionNomination.MAX_REASON} characters."
    if errors:
        raise ValidationError(errors)
    pending = RecognitionNomination.objects.filter(
        organization=organization, status=RecognitionNomination.Status.PENDING
    )
    if pending.count() >= MAX_PENDING_PER_ORGANIZATION:
        raise ValidationError(
            "Your organisation has too many nominations waiting. Try again once they are reviewed."
        )
    if RecognitionAward.objects.filter(user=report.researcher, key=key, revoked_at__isnull=True).exists():
        raise ValidationError({"key": "This researcher already holds that recognition."})
    try:
        with transaction.atomic():
            nomination = RecognitionNomination.objects.create(
                organization=organization,
                nominated_by=owner,
                researcher=report.researcher,
                report=report,
                key=key,
                reason=reason,
            )
    except IntegrityError:
        raise ValidationError(
            {"key": "Your organisation already has a nomination for this researcher waiting for review."}
        ) from None
    record_event(
        NOMINATED, actor=owner, target=nomination, summary="Recognition nomination made.", request=request
    )
    return nomination


def nominations_for(organization):
    return RecognitionNomination.objects.filter(organization=organization).select_related(
        "researcher", "report"
    )


def award(admin, researcher, *, key, citation, nomination=None, request=None):
    _require_admin(admin)
    citation = (citation or "").strip()
    recognition = catalogue.get(key)
    errors = {}
    if recognition is None or not recognition.is_open():
        errors["key"] = "Choose one of the listed recognitions."
    if not citation:
        errors["citation"] = "Write a short public citation."
    elif len(citation) > RecognitionAward.MAX_CITATION:
        errors["citation"] = f"Keep the citation under {RecognitionAward.MAX_CITATION} characters."
    elif problem := _public_text_problem(citation):
        errors["citation"] = problem
    if researcher is None or not researcher.is_active or is_platform_admin(researcher):
        errors["researcher"] = "Recognition goes to an active researcher account."
    if errors:
        raise ValidationError(errors)
    try:
        with transaction.atomic():
            if nomination is not None:
                updated = RecognitionNomination.objects.filter(
                    pk=nomination.pk, status=RecognitionNomination.Status.PENDING
                ).update(
                    status=RecognitionNomination.Status.AWARDED, decided_by=admin, decided_at=timezone.now()
                )
                if not updated:
                    raise ValidationError("This nomination has already been decided.")
            granted = RecognitionAward.objects.create(
                user=researcher, key=key, citation=citation, awarded_by=admin, nomination=nomination
            )
    except IntegrityError:
        raise ValidationError({"key": "This researcher already holds that recognition."}) from None
    record_event(AWARDED, actor=admin, target=granted, summary="Recognition awarded.", request=request)
    return granted


def decline(admin, nomination, *, request=None):
    _require_admin(admin)
    updated = RecognitionNomination.objects.filter(
        pk=nomination.pk, status=RecognitionNomination.Status.PENDING
    ).update(status=RecognitionNomination.Status.DECLINED, decided_by=admin, decided_at=timezone.now())
    if not updated:
        raise ValidationError("This nomination has already been decided.")
    record_event(
        DECLINED, actor=admin, target=nomination, summary="Recognition nomination declined.", request=request
    )


def revoke(admin, granted, *, request=None):
    """Withdraw an award (for example, one made in error). It disappears from
    any showcase at once; the record is kept for the audit trail."""
    _require_admin(admin)
    updated = RecognitionAward.objects.filter(pk=granted.pk, revoked_at__isnull=True).update(
        revoked_at=timezone.now()
    )
    if not updated:
        raise ValidationError("This recognition was already withdrawn.")
    record_event(REVOKED, actor=admin, target=granted, summary="Recognition withdrawn.", request=request)
