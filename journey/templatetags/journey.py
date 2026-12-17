"""Template tags that let existing pages show Journey panels without any
change to their views. Every tag renders nothing unless the Journey is
switched on and visible to the signed-in user."""

from django import template
from django.templatetags.static import static
from django.urls import reverse

from journey import services
from journey.content import get_content

register = template.Library()


@register.filter
def case_url(case):
    return reverse("journey:case", args=[case.chapter, case.slug])


# Changes whenever the artwork changes, so browsers never keep an old copy.
ART_VERSION = "1"


@register.filter
def milestone_art(name):
    return f"{static(f'img/milestones/{name}.svg')}?v={ART_VERSION}"


def _user(context):
    request = context.get("request")
    return getattr(request, "user", None)


@register.inclusion_tag("journey/_dashboard_card.html", takes_context=True)
def journey_dashboard_card(context):
    user = _user(context)
    if user is None or not services.is_visible(user) or get_content().is_empty:
        return {"show": False}
    overview = services.overview(user)
    latest = max(overview.earned, key=lambda state: state.earned_at, default=None)
    return {
        "show": True,
        "overview": overview,
        "latest": latest,
        "suggestion": next_practice_step(overview, context.get("activity") or ()),
    }


def next_practice_step(overview, activity):
    """F21: the practice case matching the researcher's most recent coaching
    outcome, if it isn't completed yet. Uses the dashboard's own recent
    activity (already loaded), so it costs no extra queries. Returns None to
    fall back to the next case in the suggested order."""
    from feedback.services import practice_key_for

    for kind, _when, item in activity:
        if kind != "status":
            continue
        report = item.report
        if report.status != item.to_status:
            continue  # the report has moved on since (for example, reopened)
        key = practice_key_for(item.to_status, report.suggested_severity, report.final_severity)
        state = overview.states.get(key) if key else None
        if state is not None and not state.is_done:
            return {"case": state.case, "reference": report.reference, "status": item.get_to_status_display()}
    return None


@register.inclusion_tag("journey/_scope_glance.html", takes_context=True)
def journey_scope_glance(context, program, in_scope_assets, out_of_scope_assets):
    user = _user(context)
    if user is None or not services.is_visible(user):
        return {"show": False}
    asset_types = sorted({asset.get_asset_type_display() for asset in in_scope_assets})
    content = get_content()
    practice = next((c for c in content.published_cases() if c.chapter == "scope"), None)
    return {
        "show": True,
        "program": program,
        "in_count": len(in_scope_assets),
        "out_count": len(out_of_scope_assets),
        "asset_types": asset_types,
        "has_exclusions": bool((program.exclusions or "").strip()),
        "has_rules": bool((program.testing_rules or "").strip()),
        "has_disclosure": bool((program.disclosure_policy or "").strip()),
        "has_safe_harbor": bool((program.safe_harbor or "").strip()),
        "practice": practice,
    }


@register.inclusion_tag("journey/_report_tips.html", takes_context=True)
def journey_report_tips(context):
    user = _user(context)
    if user is None or not services.is_visible(user):
        return {"show": False}
    content = get_content()
    practice = next((c for c in content.published_cases() if c.chapter == "report-craft"), None)
    return {"show": True, "practice": practice}
