"""Write sign-in and account events to the audit log.

Never stored: passwords (Django already masks them in the signal's
credentials and these receivers never read them), session keys, request
bodies, or a typed email that matches no account.
"""

from axes.signals import user_locked_out
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import post_save
from django.dispatch import receiver

from audit.services import record_event

from .managers import UserManager
from .models import User


@receiver(post_save, sender=User, dispatch_uid="audit_admin_created")
def on_user_created(sender, instance, created, raw=False, **kwargs):
    """Record every new administrator account.

    Django's built-in `createsuperuser` command is left unchanged: it creates the
    account through the manager, which saves it and fires this signal. Any other
    code path that creates an administrator is recorded the same way. There is
    no web page that creates administrators.
    """
    if created and not raw and (instance.is_staff or instance.is_superuser):
        record_event(
            "account.admin_created",
            target=instance,
            summary="Administrator account created",
        )


def _account_for(email):
    email = UserManager.normalize_email(email)
    if not email:
        return None
    return get_user_model().objects.filter(email=email).first()


@receiver(user_logged_in, dispatch_uid="audit_user_logged_in")
def on_logged_in(sender, request, user, **kwargs):
    record_event("auth.login", actor=user, target=user, summary="Signed in", request=request)


@receiver(user_logged_out, dispatch_uid="audit_user_logged_out")
def on_logged_out(sender, request, user, **kwargs):
    if user is not None:
        record_event("auth.logout", actor=user, target=user, summary="Signed out", request=request)


@receiver(user_login_failed, dispatch_uid="audit_user_login_failed")
def on_login_failed(sender, credentials, request=None, **kwargs):
    account = _account_for((credentials or {}).get("username"))
    record_event(
        "auth.login_failed",
        target=account,
        summary="Failed sign-in" if account else "Failed sign-in for unknown account",
        request=request,
    )


@receiver(user_locked_out, dispatch_uid="audit_user_locked_out")
def on_locked_out(sender, request=None, username=None, ip_address=None, **kwargs):
    account = _account_for(username)
    record_event(
        "auth.lockout",
        target=account,
        summary="Sign-in locked after repeated failures" if account else "Sign-in locked for unknown account",
        request=request,
    )
