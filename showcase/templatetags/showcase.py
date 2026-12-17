from django import template

from .. import services
from ..models import RecognitionNomination

register = template.Library()


@register.inclusion_tag("showcase/_nominate_panel.html", takes_context=True)
def nominate_panel(context, report):
    """Triage: offer a recognition nomination for this report's researcher."""
    request = context.get("request")
    user = getattr(request, "user", None)
    if user is None or not services.can_nominate(user, report):
        return {"show": False}
    pending = RecognitionNomination.objects.filter(
        report=report, nominated_by=user, status=RecognitionNomination.Status.PENDING
    ).exists()
    return {"show": True, "report": report, "pending": pending}
