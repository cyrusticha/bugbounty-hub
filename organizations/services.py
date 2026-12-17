"""Every change to an organization goes through these functions.

Each one checks who is acting, validates, saves and writes the audit entry
inside one database transaction, so either everything is saved or nothing is.
Audit summaries are fixed wording: no names, descriptions or websites.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils.text import slugify

from audit.services import record_event
from core.permissions import is_platform_admin

from .models import Organization, OrganizationMembership

EDITABLE_FIELDS = ("name", "description", "website")
SAVE_FAILED = "The organization could not be saved. Please check the details and try again."


def unique_slug(name):
    """A slug from the name, with -2, -3... added when it is already taken."""
    base = slugify(name)[:120].strip("-") or "organization"
    candidate, number = base, 1
    while Organization.objects.filter(slug=candidate).exists():
        number += 1
        candidate = f"{base}-{number}"
    return candidate


def _check_can_act(user):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    if is_platform_admin(user):
        raise PermissionDenied("Administrators cannot create or manage organizations.")


def create_organization(user, *, name, description, website="", request=None):
    """Create an organization with `user` as its owner. Returns the organization."""
    _check_can_act(user)
    try:
        with transaction.atomic():
            if OrganizationMembership.objects.filter(
                user=user, role=OrganizationMembership.Role.OWNER
            ).exists():
                raise ValidationError("You already own an organization.")
            organization = Organization(name=name, description=description, website=website)
            organization.normalize()
            organization.slug = unique_slug(organization.name)
            organization.full_clean()
            organization.save()
            OrganizationMembership.objects.create(
                user=user, organization=organization, role=OrganizationMembership.Role.OWNER
            )
            record_event(
                "organization.created",
                actor=user,
                target=organization,
                summary="Organization created",
                request=request,
            )
    except IntegrityError as error:
        # Backstop for a simultaneous duplicate (two tabs, double click): the
        # database constraints refused it and the transaction was rolled back.
        raise ValidationError(SAVE_FAILED) from error
    return organization


def update_organization(user, organization, *, name, description, website="", request=None):
    """Update the profile of an organization `user` owns.

    Returns (organization, changed). Nothing is saved or audited when no value changed.
    """
    _check_can_act(user)
    try:
        return _update(user, organization, name, description, website, request)
    except IntegrityError as error:
        raise ValidationError(SAVE_FAILED) from error


def _update(user, organization, name, description, website, request):
    with transaction.atomic():
        current = Organization.objects.select_for_update().get(pk=organization.pk)
        is_owner = OrganizationMembership.objects.filter(
            user=user, organization=current, role=OrganizationMembership.Role.OWNER
        ).exists()
        if not is_owner:
            raise PermissionDenied
        proposed = Organization(name=name, description=description, website=website)
        proposed.normalize()
        changed = [f for f in EDITABLE_FIELDS if getattr(current, f) != getattr(proposed, f)]
        if not changed:
            return current, False
        for field in changed:
            setattr(current, field, getattr(proposed, field))
        current.full_clean()
        current.save()
        record_event(
            "organization.updated",
            actor=user,
            target=current,
            summary="Organization profile updated",
            request=request,
        )
    return current, True
