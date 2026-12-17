"""Helpers used by django-axes (configured in settings as dotted paths)."""

from .managers import UserManager


def lockout_username(request, credentials):
    """Return the email used for lockout counting, normalised like stored emails.

    "Alice@Example.com " and "alice@example.com" therefore count against the
    same email, combined with the client IP address.
    """
    raw = None
    if credentials:
        raw = credentials.get("username")
    if raw is None and request is not None:
        raw = request.POST.get("username")
    return UserManager.normalize_email(raw)
