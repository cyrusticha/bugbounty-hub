"""Administrator actions on accounts (FR-ADMIN-02 and the temporary-password
proposal in Revision 4 Part 7). Audit summaries are fixed wording: never the
email, display name, reason text or any password."""

import secrets

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from audit.services import record_event
from core.permissions import is_platform_admin

ADMIN_ACCOUNTS = "Administrator accounts are managed from the command line, not from these screens."


def _check(admin, account):
    if not (admin.is_authenticated and admin.is_active and is_platform_admin(admin)):
        raise PermissionDenied
    if account.pk == admin.pk:
        raise ValidationError("You cannot do this to your own account.")
    if is_platform_admin(account):
        raise ValidationError(ADMIN_ACCOUNTS)


def _lock(account):
    return get_user_model().objects.select_for_update().get(pk=account.pk)


@transaction.atomic
def suspend_account(admin, account, *, reason, request=None):
    """FR-AUTH-07 / FR-ADMIN-02: the user can no longer sign in, and any open
    session ends on its next request. Their reports and programs are kept."""
    _check(admin, account)
    current = _lock(account)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason for the suspension."})
    if len(reason) > 2000:
        raise ValidationError({"reason": "Keep the reason under 2,000 characters."})
    if not current.is_active:
        raise ValidationError("This account is already suspended.")
    current.is_active, current.suspended_reason = False, reason
    current.save(update_fields=["is_active", "suspended_reason"])
    record_event(
        "account.suspended",
        actor=admin,
        target=current,
        summary="Account suspended by an administrator",
        request=request,
    )
    return current


@transaction.atomic
def restore_account(admin, account, *, request=None):
    _check(admin, account)
    current = _lock(account)
    if current.is_active:
        raise ValidationError("This account is not suspended.")
    current.is_active, current.suspended_reason = True, ""
    current.save(update_fields=["is_active", "suspended_reason"])
    record_event(
        "account.reactivated",
        actor=admin,
        target=current,
        summary="Account reactivated by an administrator",
        request=request,
    )
    return current


@transaction.atomic
def set_temporary_password(admin, account, *, request=None):
    """Give the user a random temporary password, shown once to the
    administrator. Their existing sessions end (the password changed), and
    after signing in they must choose a new password before anything else."""
    _check(admin, account)
    current = _lock(account)
    password = secrets.token_urlsafe(12)
    current.set_password(password)
    current.must_change_password = True
    current.save(update_fields=["password", "must_change_password"])
    record_event(
        "account.temporary_password_set",
        actor=admin,
        target=current,
        summary="Temporary password set by an administrator",
        request=request,
    )
    return password
