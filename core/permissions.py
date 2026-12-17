"""Shared permission helpers. Every organization-side query and page uses these."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect


def is_platform_admin(user):
    """Administrators are staff accounts, created only with createsuperuser."""
    return bool(user.is_authenticated and (user.is_staff or user.is_superuser))


def user_organization_ids(user):
    """IDs of the organizations `user` belongs to (any role). Empty for visitors."""
    from organizations.models import OrganizationMembership

    if not user.is_authenticated:
        return []
    return list(OrganizationMembership.objects.filter(user=user).values_list("organization_id", flat=True))


def owned_organization(user):
    """The organization `user` owns, or None."""
    from organizations.models import Organization, OrganizationMembership

    if not user.is_authenticated:
        return None
    return Organization.objects.filter(
        memberships__user=user, memberships__role=OrganizationMembership.Role.OWNER
    ).first()


class OrgOwnerRequiredMixin(LoginRequiredMixin):
    """Page guard for organization-owner pages.

    The organization always comes from the signed-in user, never from the URL,
    so there is no identifier anyone could change to reach another organization.
    Visitors go to sign-in; administrators get 403; users without an
    organization are sent to the create page.
    """

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if is_platform_admin(request.user):
            raise PermissionDenied
        self.organization = owned_organization(request.user)
        if self.organization is None:
            return redirect("organizations:create")
        return super().dispatch(request, *args, **kwargs)


class AdminRequiredMixin(LoginRequiredMixin):
    """Page guard for the administrator area: visitors go to sign-in, everyone
    who is not a platform administrator gets 403."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not is_platform_admin(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)
