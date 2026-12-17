from django.core.exceptions import ValidationError
from django.core.validators import validate_ipv46_address

from .models import AuditLog


def client_ip(request):
    """The client IP as seen by Django. Proxy headers are deliberately not trusted."""
    if request is None:
        return None
    ip = request.META.get("REMOTE_ADDR")
    try:
        validate_ipv46_address(ip)
    except ValidationError:
        return None
    return ip


def record_event(action, *, actor=None, target=None, summary="", request=None):
    """Append one audit entry.

    `summary` must be fixed wording written by the caller, never request data,
    passwords, tokens or report evidence.
    """
    if actor is not None and not getattr(actor, "is_authenticated", False):
        actor = None
    target_type = target_id = ""
    if target is not None:
        target_type = target._meta.label_lower
        target_id = str(target.pk)
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        summary=summary[:255],
        ip_address=client_ip(request),
    )
