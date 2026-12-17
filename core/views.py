import json
import logging

from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

csp_logger = logging.getLogger("csp")

MAX_REPORT_BYTES = 16 * 1024
REPORT_FIELDS = (
    "document-uri",
    "violated-directive",
    "effective-directive",
    "blocked-uri",
    "source-file",
    "line-number",
)


class HomeView(TemplateView):
    """Landing page: explains the platform, shows live numbers and the newest
    open programs, and links to the directory, sign-in and registration."""

    template_name = "core/home.html"

    def get_context_data(self, **kwargs):
        from django.db.models import Max

        from programs.models import ProgramStatus
        from programs.views import IN_SCOPE_COUNT, visible_programs
        from reports.models import Report

        open_programs = visible_programs().filter(status=ProgramStatus.PUBLISHED)
        return super().get_context_data(
            program_count=open_programs.count(),
            organization_count=open_programs.values("organization").distinct().count(),
            report_count=Report.objects.submitted().count(),
            latest=open_programs.select_related("organization")
            .annotate(top_reward_minor=Max("reward_tiers__max_amount_minor"), in_scope_count=IN_SCOPE_COUNT)
            .order_by("-published_at", "-id")[:3],
            **kwargs,
        )


def _clean(value):
    """Short, single-line text: reports come from browsers and are untrusted."""
    text = "".join(ch for ch in str(value) if ch.isprintable())
    return text[:200]


@csrf_exempt  # browsers send violation reports without a CSRF token
@require_POST
def csp_report(request):
    """Receives Content-Security-Policy violation reports (Revision 4 Part 7)
    and writes a short line to the log. Nothing is stored in the database and
    nothing in the report is trusted or executed. Returns 204."""
    if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_REPORT_BYTES:
        return HttpResponse(status=413)
    body = request.body[: MAX_REPORT_BYTES + 1]
    if len(body) > MAX_REPORT_BYTES:
        return HttpResponse(status=413)
    try:
        payload = json.loads(body or b"{}")
    except ValueError, UnicodeDecodeError:
        return HttpResponse(status=400)
    report = payload.get("csp-report") if isinstance(payload, dict) else None
    if not isinstance(report, dict):
        return HttpResponse(status=400)
    details = ", ".join(f"{name}={_clean(report[name])}" for name in REPORT_FIELDS if name in report)
    csp_logger.warning("CSP violation: %s", details)
    return HttpResponse(status=204)
