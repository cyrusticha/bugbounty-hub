"""Panels that existing report pages include without changes to their views.
Each renders nothing unless FEEDBACK_ENABLED is on."""

from django import template

from feedback import services
from feedback.models import COACHING_STATUSES, ThankYouNote
from feedback.outcomes import EXPLANATIONS, STARTERS
from feedback.practice import practice_case

register = template.Library()


def _user(context):
    request = context.get("request")
    return getattr(request, "user", None)


@register.inclusion_tag("feedback/_coaching_picker.html", takes_context=True)
def coaching_picker(context):
    """Triage: "Start from a template" for the status reason box."""
    organization = context.get("organization")
    if not services.is_enabled() or organization is None:
        return {"show": False}
    coaching = {status.value for status in COACHING_STATUSES}
    own = list(services.templates_for(organization))
    starters = [
        {"status": status, "title": title, "body": body}
        for _key, status, title, body in STARTERS
        if status in coaching
    ]
    return {"show": True, "own": own, "starters": starters}


@register.inclusion_tag("feedback/_thanks_panel.html", takes_context=True)
def thanks_panel(context, report):
    """Triage: the note already sent, or a link to send one."""
    if not services.is_enabled():
        return {"show": False}
    note = ThankYouNote.objects.filter(report=report).first()
    can_send = note is None and report.status in services.THANKABLE
    return {"show": note is not None or can_send, "note": note, "can_send": can_send, "report": report}


@register.inclusion_tag("feedback/_report_feedback.html", takes_context=True)
def report_feedback(context, report):
    """Researcher report page: the thank-you note, what the outcome usually
    means and the matching practice case."""
    user = _user(context)
    if not services.is_enabled() or user is None:
        return {"show": False}
    note = ThankYouNote.objects.filter(report=report).select_related("author").first()
    explanation = EXPLANATIONS.get(report.status)
    practice = practice_case(
        user, services.practice_key_for(report.status, report.suggested_severity, report.final_severity)
    )
    return {
        "show": bool(note or explanation),
        "note": note,
        "explanation": explanation,
        "practice": practice,
        "report": report,
    }
