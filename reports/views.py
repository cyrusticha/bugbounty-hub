"""Report pages.

Researcher pages load reports only through Report.objects.for_researcher(user);
triage pages only through Report.objects.for_organizations(...) for the
signed-in owner's organization. Anything outside that scope is 404, so a
reference or draft ID grants nothing (section 2.4, NFR-02).
"""

from functools import cached_property

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import TemplateView

from audit.services import record_event
from core.permissions import AdminRequiredMixin, OrgOwnerRequiredMixin
from programs.money import from_minor
from programs.views import visible_programs

from . import services
from .forms import (
    DisputeForm,
    MessageForm,
    MyReportsFilterForm,
    QueueFilterForm,
    ReportForm,
    ResolveDisputeForm,
    RewardForm,
    SeverityForm,
    StatusForm,
)
from .models import OUTCOME_STATUSES, Dispute, Message, Report, ReportStatus, RewardDecision

PAGE_SIZE = 25
OPEN_STATUSES = [
    ReportStatus.SUBMITTED,
    ReportStatus.TRIAGING,
    ReportStatus.NEEDS_INFO,
    ReportStatus.ACCEPTED,
]


def add_errors(form, error):
    if hasattr(error, "error_dict"):
        for field, field_messages in error.message_dict.items():
            target = field if field in form.fields and field != NON_FIELD_ERRORS else None
            for message in field_messages:
                form.add_error(target, message)
    else:
        for message in error.messages:
            form.add_error(None, message)


def query_without_page(request):
    query = request.GET.copy()
    query.pop("page", None)
    return query.urlencode()


# --- researcher: writing ------------------------------------------------------------


class ReportFormMixin(LoginRequiredMixin):
    template_name = "reports/form.html"

    def render_form(self, form, program, report=None, status=200):
        context = {"form": form, "program": program, "report": report}
        return render(self.request, self.template_name, context, status=status)

    def handle(self, form, program, report):
        """Save the draft, then submit if asked. Returns a response."""
        action = self.request.POST.get("action")
        if not form.is_valid():
            return self.render_form(form, program, report)
        try:
            if report is None:
                report = services.create_draft(self.request.user, program, form.content())
            else:
                report = services.save_draft(self.request.user, report, form.content())
        except ValidationError as error:
            add_errors(form, error)
            return self.render_form(form, program, report)
        if action != "submit":
            messages.success(self.request, "Draft saved. Only you can see it.")
            return redirect("reports:edit_draft", pk=report.pk)
        try:
            report = services.submit(
                self.request.user,
                report,
                form.content(),
                declaration=form.cleaned_data.get("declaration"),
                request=self.request,
            )
        except ValidationError as error:
            add_errors(form, error)
            messages.warning(self.request, "Your draft was saved, but it cannot be submitted yet.")
            return self.render_form(form, program, report)
        messages.success(self.request, f"Report submitted as {report.reference}.")
        return redirect("reports:detail", reference=report.reference)


class ReportCreateView(ReportFormMixin, View):
    """Start a report on a program. Refusals (own organization, administrator,
    program not accepting reports) show a page explaining why."""

    @cached_property
    def program(self):
        return get_object_or_404(visible_programs().select_related("organization"), slug=self.kwargs["slug"])

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            refusal = services.reporting_refusal(request.user, self.program)
            if refusal:
                return render(
                    request, "reports/refused.html", {"program": self.program, "reason": refusal}, status=403
                )
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return self.render_form(ReportForm(program=self.program), self.program)

    def post(self, request, *args, **kwargs):
        return self.handle(ReportForm(request.POST, program=self.program), self.program, None)


class DraftMixin(LoginRequiredMixin):
    @cached_property
    def report(self):
        drafts = Report.objects.for_researcher(self.request.user).filter(status=ReportStatus.DRAFT)
        return get_object_or_404(drafts.select_related("program__organization"), pk=self.kwargs["pk"])


class DraftEditView(DraftMixin, ReportFormMixin, View):
    def get(self, request, *args, **kwargs):
        form = ReportForm(instance=self.report, program=self.report.program)
        refusal = services.reporting_refusal(request.user, self.report.program)
        if refusal:
            messages.warning(request, f"{refusal} You can keep or delete this draft.")
        return self.render_form(form, self.report.program, self.report)

    def post(self, request, *args, **kwargs):
        form = ReportForm(request.POST, instance=self.report, program=self.report.program)
        return self.handle(form, self.report.program, self.report)


class DraftDeleteView(DraftMixin, TemplateView):
    template_name = "reports/draft_delete.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(report=self.report, **kwargs)

    def post(self, request, *args, **kwargs):
        services.delete_draft(request.user, self.report)
        messages.success(request, "Draft deleted.")
        return redirect("reports:mine")


# --- researcher: following ----------------------------------------------------------


class MyReportsView(LoginRequiredMixin, TemplateView):
    template_name = "reports/list.html"

    def get_context_data(self, **kwargs):
        form = MyReportsFilterForm(self.request.GET or None)
        reports = Report.objects.for_researcher(self.request.user).select_related("program__organization")
        if form.is_bound and form.is_valid() and form.cleaned_data["status"]:
            reports = reports.filter(status=form.cleaned_data["status"])
        page = Paginator(reports, PAGE_SIZE).get_page(self.request.GET.get("page"))
        return super().get_context_data(
            form=form, page=page, query=query_without_page(self.request), **kwargs
        )


class ReportDetailView(LoginRequiredMixin, TemplateView):
    """The researcher's view: content, history, public messages, reply box.
    Internal notes never reach this page (FR-REPORT-06)."""

    template_name = "reports/detail.html"

    @cached_property
    def report(self):
        reports = Report.objects.for_researcher(self.request.user).submitted()
        return get_object_or_404(
            reports.select_related("program__organization", "category", "program_revision", "duplicate_of"),
            reference=self.kwargs["reference"],
        )

    def get_context_data(self, form=None, **kwargs):
        report = self.report
        return super().get_context_data(
            report=report,
            history=report.status_changes.select_related("actor"),
            messages_list=report.messages.filter(visibility=Message.Visibility.PUBLIC).select_related(
                "author"
            ),
            form=form or (None if report.is_closed else MessageForm()),
            reward=RewardDecision.objects.filter(report=report).first(),
            disputes=report.disputes.all(),
            can_dispute=services.can_dispute(self.request.user, report),
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        form = MessageForm(request.POST)
        if form.is_valid():
            try:
                services.add_message(
                    request.user, self.report, body=form.cleaned_data["body"], request=request
                )
            except ValidationError as error:
                add_errors(form, error)
            else:
                messages.success(request, "Message sent.")
                return redirect("reports:detail", reference=self.report.reference)
        return self.render_to_response(self.get_context_data(form=form))


class DisputeCreateView(LoginRequiredMixin, TemplateView):
    """FR-DISPUTE-01: the researcher contests an outcome or a Closed report."""

    template_name = "reports/dispute_form.html"

    @cached_property
    def report(self):
        reports = Report.objects.for_researcher(self.request.user).submitted()
        return get_object_or_404(reports.select_related("program"), reference=self.kwargs["reference"])

    def get_context_data(self, **kwargs):
        kwargs.setdefault("form", DisputeForm())
        return super().get_context_data(report=self.report, **kwargs)

    def post(self, request, *args, **kwargs):
        form = DisputeForm(request.POST)
        if form.is_valid():
            try:
                services.open_dispute(
                    request.user, self.report, reason=form.cleaned_data["reason"], request=request
                )
            except ValidationError as error:
                add_errors(form, error)
            else:
                messages.success(request, "Dispute opened. An administrator will review it.")
                return redirect("reports:detail", reference=self.report.reference)
        return self.render_to_response(self.get_context_data(form=form))


# --- organization: triage -------------------------------------------------------------


class TriageQueueView(OrgOwnerRequiredMixin, TemplateView):
    """FR-TRIAGE-01: reports to the owner's programs, filterable."""

    template_name = "reports/triage/queue.html"

    def get_context_data(self, **kwargs):
        programs = self.organization.programs.exclude(status="draft").order_by("title")
        form = QueueFilterForm(self.request.GET or None, programs=programs)
        reports = Report.objects.for_organizations([self.organization.pk]).select_related(
            "program", "researcher"
        )
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["program"]:
                reports = reports.filter(program=data["program"])
            if data["status"] == "open":
                reports = reports.filter(status__in=OPEN_STATUSES)
            elif data["status"]:
                reports = reports.filter(status=data["status"])
            if data["severity"] == "none":
                reports = reports.filter(final_severity__isnull=True)
            elif data["severity"]:
                reports = reports.filter(final_severity=data["severity"])
        page = Paginator(reports, PAGE_SIZE).get_page(self.request.GET.get("page"))
        return super().get_context_data(
            organization=self.organization,
            form=form,
            page=page,
            query=query_without_page(self.request),
            **kwargs,
        )


class TriageDetailView(OrgOwnerRequiredMixin, TemplateView):
    """The triage workspace: content with the asset snapshot, status and
    severity controls, public messages and internal notes."""

    template_name = "reports/triage/detail.html"

    @cached_property
    def report(self):
        reports = Report.objects.for_organizations([self.organization.pk])
        return get_object_or_404(
            reports.select_related("program", "researcher", "category", "program_revision", "duplicate_of"),
            reference=self.kwargs["reference"],
        )

    def get_context_data(self, **kwargs):
        report = self.report
        open_report = not report.is_closed
        kwargs.setdefault(
            "status_form", StatusForm(report=report) if services.allowed_transitions(report.status) else None
        )
        kwargs.setdefault(
            "severity_form",
            SeverityForm(initial={"severity": report.final_severity}) if open_report else None,
        )
        kwargs.setdefault("message_form", MessageForm(allow_internal=True) if open_report else None)
        reward = RewardDecision.objects.filter(report=report).first()
        if report.status in services.REWARDABLE:
            initial = {"decision": reward.decision, "note": reward.note} if reward else {}
            if reward and reward.amount_minor:
                initial["amount"] = from_minor(reward.amount_minor, reward.currency)
            kwargs.setdefault(
                "reward_form", RewardForm(initial=initial, currency=report.program.reward_currency)
            )
        return super().get_context_data(
            organization=self.organization,
            report=report,
            history=report.status_changes.select_related("actor"),
            severity_history=report.severity_changes.select_related("actor"),
            messages_list=report.messages.select_related("author"),
            outcome_statuses=[status.value for status in OUTCOME_STATUSES],
            reward=reward,
            disputes=report.disputes.all(),
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        kind = request.POST.get("form")
        report = self.report
        try:
            if kind == "status":
                form = StatusForm(request.POST, report=report)
                if form.is_valid():
                    data = form.cleaned_data
                    services.change_status(
                        request.user,
                        report,
                        new_status=data["new_status"],
                        expected_status=data["expected_status"],
                        reason=data["reason"],
                        duplicate_of=data["duplicate_of"],
                        request=request,
                    )
                    messages.success(request, "Status updated.")
                    return redirect("reports:triage_detail", reference=report.reference)
                return self.render_to_response(self.get_context_data(status_form=form))
            if kind == "severity":
                form = SeverityForm(request.POST)
                if form.is_valid():
                    services.set_severity(request.user, report, request=request, **form.cleaned_data)
                    messages.success(request, "Final severity saved.")
                    return redirect("reports:triage_detail", reference=report.reference)
                return self.render_to_response(self.get_context_data(severity_form=form))
            if kind == "reward":
                form = RewardForm(request.POST, currency=report.program.reward_currency)
                if form.is_valid():
                    data = form.cleaned_data
                    services.record_reward(
                        request.user,
                        report,
                        decision=data["decision"],
                        amount_minor=data["amount_minor"],
                        note=data["note"],
                        request=request,
                    )
                    messages.success(request, "Reward decision saved.")
                    return redirect("reports:triage_detail", reference=report.reference)
                return self.render_to_response(self.get_context_data(reward_form=form))
            if kind == "message":
                form = MessageForm(request.POST, allow_internal=True)
                if form.is_valid():
                    services.add_message(request.user, report, request=request, **form.cleaned_data)
                    note = form.cleaned_data["visibility"] == Message.Visibility.INTERNAL
                    messages.success(
                        request, "Internal note added." if note else "Message sent to the researcher."
                    )
                    return redirect("reports:triage_detail", reference=report.reference)
                return self.render_to_response(self.get_context_data(message_form=form))
        except ValidationError as error:
            add_errors(form, error)
            return self.render_to_response(self.get_context_data(**{f"{kind}_form": form}))
        except PermissionDenied:
            raise
        messages.error(request, "Unknown action.")
        return redirect("reports:triage_detail", reference=report.reference)


# --- administrator: disputes (FR-DISPUTE-02) -------------------------------------------


class AdminDisputeListView(AdminRequiredMixin, TemplateView):
    template_name = "reports/admin/disputes.html"

    def get_context_data(self, **kwargs):
        disputes = Dispute.objects.select_related("report__program__organization", "raised_by")
        return super().get_context_data(
            open_disputes=disputes.filter(status=Dispute.Status.OPEN).order_by("created_at"),
            resolved=disputes.filter(status=Dispute.Status.RESOLVED).order_by("-resolved_at")[:20],
            **kwargs,
        )


class AdminDisputeDetailView(AdminRequiredMixin, TemplateView):
    """The full report, both sides' messages and internal notes, the resolution
    form and a message box visible to both sides. Every view of the report is
    written to the audit log (FR-ADMIN-06)."""

    template_name = "reports/admin/dispute_detail.html"

    @cached_property
    def dispute(self):
        return get_object_or_404(
            Dispute.objects.select_related(
                "report__program__organization", "report__researcher", "raised_by"
            ),
            pk=self.kwargs["pk"],
        )

    def get(self, request, *args, **kwargs):
        record_event(
            "report.viewed_by_admin",
            actor=request.user,
            target=self.dispute.report,
            summary="Administrator viewed report for a dispute",
            request=request,
        )
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        report = self.dispute.report
        if self.dispute.is_open:
            kwargs.setdefault("resolve_form", ResolveDisputeForm())
            kwargs.setdefault("message_form", MessageForm())
        return super().get_context_data(
            dispute=self.dispute,
            report=report,
            history=report.status_changes.select_related("actor"),
            messages_list=report.messages.select_related("author"),
            reward=RewardDecision.objects.filter(report=report).first(),
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        kind = request.POST.get("form")
        if kind not in ("resolve", "message"):
            messages.error(request, "Unknown action.")
            return redirect("reports:admin_dispute", pk=self.dispute.pk)
        form = ResolveDisputeForm(request.POST) if kind == "resolve" else MessageForm(request.POST)
        if form.is_valid():
            try:
                if kind == "resolve":
                    services.resolve_dispute(request.user, self.dispute, request=request, **form.cleaned_data)
                    messages.success(request, "Dispute resolved.")
                else:
                    services.add_message(request.user, self.dispute.report, body=form.cleaned_data["body"])
                    messages.success(request, "Message sent to both sides.")
                return redirect("reports:admin_dispute", pk=self.dispute.pk)
            except ValidationError as error:
                add_errors(form, error)
        return self.render_to_response(self.get_context_data(**{f"{kind}_form": form}))
