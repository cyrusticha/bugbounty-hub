"""Dashboards for each role (FR-DASH-01 to 04). Every number is a query."""

from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Sum
from django.shortcuts import redirect
from django.views.generic import TemplateView

from core.permissions import AdminRequiredMixin, is_platform_admin
from organizations.models import Organization
from programs.models import Program, ProgramStatus, Severity
from reports.models import Dispute, Message, Report, ReportStatus, RewardDecision, StatusChange

from .metrics import count_by, response_metrics, waiting_for_response

OPEN = [ReportStatus.SUBMITTED, ReportStatus.TRIAGING, ReportStatus.NEEDS_INFO, ReportStatus.ACCEPTED]
SUBMITTED_STATUSES = [(v, label) for v, label in ReportStatus.choices if v != ReportStatus.DRAFT]


def awards_by_currency(rewards):
    """Total recorded awards per currency (FR-REWARD-02). Amounts in different
    currencies are never added together."""
    return list(
        rewards.filter(decision=RewardDecision.Decision.AWARDED)
        .values("currency")
        .annotate(total=Sum("amount_minor"), count=Count("id"))
        .order_by("currency")
    )


class ResearcherDashboardView(LoginRequiredMixin, TemplateView):
    """FR-DASH-01: own drafts, open reports by status, recent activity, awards."""

    template_name = "dashboards/researcher.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and is_platform_admin(request.user):
            return redirect("dashboards:platform")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        user = self.request.user
        mine = Report.objects.for_researcher(user)
        status_changes = (
            StatusChange.objects.filter(report__researcher=user)
            .exclude(actor=user)
            .select_related("report")
            .order_by("-created_at")[:10]
        )
        replies = (
            Message.objects.filter(report__researcher=user, visibility=Message.Visibility.PUBLIC)
            .exclude(author=user)
            .select_related("report")
            .order_by("-created_at")[:10]
        )
        activity = sorted(
            [("status", item.created_at, item) for item in status_changes]
            + [("message", item.created_at, item) for item in replies],
            key=lambda entry: entry[1],
            reverse=True,
        )[:10]
        return super().get_context_data(
            drafts=mine.filter(status=ReportStatus.DRAFT).select_related("program")[:10],
            draft_count=mine.filter(status=ReportStatus.DRAFT).count(),
            open_counts=[
                row for row in count_by(mine.filter(status__in=OPEN), "status", ReportStatus) if row[2]
            ],
            needs_info=mine.filter(status=ReportStatus.NEEDS_INFO).select_related("program"),
            submitted_count=mine.submitted().count(),
            activity=activity,
            awards=awards_by_currency(RewardDecision.objects.filter(report__researcher=user)),
            **kwargs,
        )


def organization_dashboard(organization):
    """FR-DASH-02 context for the /org/ overview."""
    reports = Report.objects.for_organizations([organization.pk])
    programs = []
    for program in organization.programs.order_by("title"):
        program_reports = reports.filter(program=program)
        programs.append(
            {
                "program": program,
                "total": program_reports.count(),
                "open": program_reports.filter(status__in=OPEN).count(),
                "by_status": [row for row in count_by(program_reports, "status", ReportStatus) if row[2]],
                "metrics": response_metrics(program_reports),
                "waiting": waiting_for_response(program_reports),
            }
        )
    return {
        "program_rows": programs,
        "report_total": reports.count(),
        "open_total": reports.filter(status__in=OPEN).count(),
        "by_status": count_by(reports, "status", ReportStatus)[1:],  # no Draft column
        "by_severity": count_by(reports.filter(final_severity__isnull=False), "final_severity", Severity),
        "unrated": reports.filter(final_severity__isnull=True).count(),
        "metrics": response_metrics(reports),
        "waiting": waiting_for_response(reports),
        "awards": awards_by_currency(RewardDecision.objects.filter(report__in=reports)),
        "open_disputes": Dispute.objects.filter(report__in=reports, status=Dispute.Status.OPEN).count(),
    }


class PlatformDashboardView(AdminRequiredMixin, TemplateView):
    """FR-DASH-03: platform-wide counts, breakdowns, disputes and metrics."""

    template_name = "dashboards/platform.html"

    def get_context_data(self, **kwargs):
        users = get_user_model().objects.filter(is_staff=False, is_superuser=False)
        reports = Report.objects.submitted()
        return super().get_context_data(
            user_count=users.count(),
            inactive_users=users.filter(is_active=False).count(),
            organization_count=Organization.objects.count(),
            program_counts=count_by(Program.objects.all(), "status", ProgramStatus),
            suspended_programs=Program.objects.filter(is_suspended=True).count(),
            report_total=reports.count(),
            by_status=count_by(reports, "status", ReportStatus)[1:],
            by_severity=count_by(reports.filter(final_severity__isnull=False), "final_severity", Severity),
            unrated=reports.filter(final_severity__isnull=True).count(),
            open_disputes=Dispute.objects.filter(status=Dispute.Status.OPEN).select_related("report")[:10],
            open_dispute_count=Dispute.objects.filter(status=Dispute.Status.OPEN).count(),
            metrics=response_metrics(reports),
            waiting=waiting_for_response(reports),
            **kwargs,
        )
