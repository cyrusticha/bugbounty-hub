"""The administrator area (Revision 4 Stage 8, FR-ADMIN-01 to 06).

Every page uses AdminRequiredMixin: visitors go to sign-in, everyone else who
is not a platform administrator gets 403. Changes go through the services of
each app, which check the administrator again and write the audit entries.
Opening a report here is always logged (FR-ADMIN-06): administrators are never
a party to a report.
"""

from functools import cached_property

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.utils.cache import add_never_cache_headers
from django.views.generic import TemplateView

from accounts import services as account_services
from audit.models import AuditLog
from audit.services import record_event
from core.permissions import AdminRequiredMixin, is_platform_admin
from organizations.models import Organization
from programs import services as program_services
from programs.models import Program, VulnerabilityCategory
from reports.models import Report, RewardDecision

from .forms import (
    AuditFilterForm,
    CategoryForm,
    ProgramFilterForm,
    ReasonForm,
    ReportFilterForm,
    SearchForm,
    UserFilterForm,
)

PAGE_SIZE = 25
AUDIT_PAGE_SIZE = 50


def paginate(request, queryset, size=PAGE_SIZE):
    query = request.GET.copy()
    query.pop("page", None)
    return Paginator(queryset, size).get_page(request.GET.get("page")), query.urlencode()


def show_errors(request, error):
    for message in error.messages:
        messages.error(request, message)


# --- users (FR-ADMIN-01/02) ----------------------------------------------------------


class UserListView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/users.html"

    def get_context_data(self, **kwargs):
        form = UserFilterForm(self.request.GET or None)
        users = get_user_model().objects.order_by("-date_joined", "-id")
        if form.is_bound and form.is_valid():
            q, state = form.cleaned_data["q"], form.cleaned_data["state"]
            if q:
                users = users.filter(Q(email__icontains=q) | Q(display_name__icontains=q))
            if state == "active":
                users = users.filter(is_active=True)
            elif state == "suspended":
                users = users.filter(is_active=False)
            elif state == "admins":
                users = users.filter(Q(is_staff=True) | Q(is_superuser=True))
        page, query = paginate(self.request, users)
        return super().get_context_data(form=form, page=page, query=query, **kwargs)


class UserDetailView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/user_detail.html"

    @cached_property
    def account(self):
        return get_object_or_404(get_user_model(), pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        account = self.account
        kwargs.setdefault("reason_form", ReasonForm())
        return super().get_context_data(
            account=account,
            is_admin_account=is_platform_admin(account),
            is_self=account.pk == self.request.user.pk,
            memberships=account.memberships.select_related("organization"),
            report_count=Report.objects.submitted().filter(researcher=account).count(),
            recent_events=AuditLog.objects.filter(target_type="accounts.user", target_id=str(account.pk))[
                :10
            ],
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        try:
            if action == "suspend":
                form = ReasonForm(request.POST)
                if not form.is_valid():
                    return self.render_to_response(self.get_context_data(reason_form=form))
                account_services.suspend_account(
                    request.user, self.account, reason=form.cleaned_data["reason"], request=request
                )
                messages.success(request, "Account suspended. Any open session ends on its next request.")
            elif action == "restore":
                account_services.restore_account(request.user, self.account, request=request)
                messages.success(request, "Account restored.")
            elif action == "temporary_password":
                password = account_services.set_temporary_password(
                    request.user, self.account, request=request
                )
                # Shown once, in this response only: never stored, redirected or put in a message.
                response = self.render_to_response(self.get_context_data(temporary_password=password))
                add_never_cache_headers(response)
                return response
            else:
                messages.error(request, "Unknown action.")
        except ValidationError as error:
            show_errors(request, error)
        return redirect("platform_admin:user", pk=self.account.pk)


# --- organizations (FR-ADMIN-01) --------------------------------------------------------


class OrganizationListView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/organizations.html"

    def get_context_data(self, **kwargs):
        form = SearchForm(self.request.GET or None)
        organizations = Organization.objects.annotate(program_count=Count("programs")).order_by("name")
        if form.is_bound and form.is_valid() and form.cleaned_data["q"]:
            organizations = organizations.filter(name__icontains=form.cleaned_data["q"])
        page, query = paginate(self.request, organizations)
        return super().get_context_data(form=form, page=page, query=query, **kwargs)


class OrganizationDetailView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/organization_detail.html"

    def get_context_data(self, **kwargs):
        organization = get_object_or_404(Organization, pk=self.kwargs["pk"])
        reports = Report.objects.for_organizations([organization.pk])
        return super().get_context_data(
            organization=organization,
            owners=organization.memberships.select_related("user"),
            programs=organization.programs.annotate(
                report_count=Count("reports", filter=~Q(reports__status="draft"))
            ).order_by("title"),
            report_count=reports.count(),
            **kwargs,
        )


# --- programs (FR-ADMIN-01/03, FR-PROG-11) ---------------------------------------------


class ProgramListView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/programs.html"

    def get_context_data(self, **kwargs):
        form = ProgramFilterForm(self.request.GET or None)
        programs = Program.objects.select_related("organization").order_by("-created_at", "-id")
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["q"]:
                programs = programs.filter(
                    Q(title__icontains=data["q"]) | Q(organization__name__icontains=data["q"])
                )
            if data["status"]:
                programs = programs.filter(status=data["status"])
            if data["suspended"]:
                programs = programs.filter(is_suspended=data["suspended"] == "yes")
        page, query = paginate(self.request, programs)
        return super().get_context_data(form=form, page=page, query=query, **kwargs)


class ProgramDetailView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/program_detail.html"

    @cached_property
    def program(self):
        return get_object_or_404(
            Program.objects.select_related("organization", "created_by"), pk=self.kwargs["pk"]
        )

    def get_context_data(self, **kwargs):
        program = self.program
        kwargs.setdefault("reason_form", ReasonForm())
        return super().get_context_data(
            program=program,
            assets=program.assets.order_by("is_retired", "-in_scope", "id"),
            revisions=program.revisions.order_by("-number")[:10],
            report_count=Report.objects.submitted().filter(program=program).count(),
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        try:
            if action == "suspend":
                form = ReasonForm(request.POST)
                if not form.is_valid():
                    return self.render_to_response(self.get_context_data(reason_form=form))
                program_services.suspend_program(
                    request.user, self.program, reason=form.cleaned_data["reason"], request=request
                )
                messages.success(request, "Program suspended. It is hidden and cannot receive reports.")
            elif action == "restore":
                program_services.restore_program(request.user, self.program, request=request)
                messages.success(request, "Program restored.")
            else:
                messages.error(request, "Unknown action.")
        except ValidationError as error:
            show_errors(request, error)
        return redirect("platform_admin:program", pk=self.program.pk)


# --- reports (FR-ADMIN-01/06) -----------------------------------------------------------


class ReportListView(AdminRequiredMixin, TemplateView):
    """Submitted reports only: drafts stay private to their authors."""

    template_name = "platform_admin/reports.html"

    def get_context_data(self, **kwargs):
        form = ReportFilterForm(self.request.GET or None)
        reports = Report.objects.submitted().select_related("program__organization", "researcher")
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["q"]:
                reports = reports.filter(
                    Q(reference__icontains=data["q"])
                    | Q(title__icontains=data["q"])
                    | Q(program__title__icontains=data["q"])
                )
            if data["status"]:
                reports = reports.filter(status=data["status"])
        page, query = paginate(self.request, reports)
        return super().get_context_data(form=form, page=page, query=query, **kwargs)


class ReportDetailView(AdminRequiredMixin, TemplateView):
    """Read-only oversight. Every opening is written to the audit log."""

    template_name = "platform_admin/report_detail.html"

    def get(self, request, *args, **kwargs):
        self.report = get_object_or_404(
            Report.objects.submitted().select_related(
                "program__organization", "researcher", "category", "program_revision", "duplicate_of"
            ),
            reference=self.kwargs["reference"],
        )
        record_event(
            "report.viewed_by_admin",
            actor=request.user,
            target=self.report,
            summary="Administrator viewed report",
            request=request,
        )
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        report = self.report
        return super().get_context_data(
            report=report,
            history=report.status_changes.select_related("actor"),
            severity_history=report.severity_changes.select_related("actor"),
            messages_list=report.messages.select_related("author"),
            reward=RewardDecision.objects.filter(report=report).first(),
            disputes=report.disputes.all(),
            **kwargs,
        )


# --- audit log (FR-ADMIN-04/05) ----------------------------------------------------------


class AuditLogView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/audit.html"

    def get_context_data(self, **kwargs):
        form = AuditFilterForm(self.request.GET or None)
        entries = AuditLog.objects.select_related("actor")
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["actor"]:
                entries = entries.filter(actor__email__icontains=data["actor"])
            if data["action"]:
                entries = entries.filter(action=data["action"])
            if data["date_from"]:
                entries = entries.filter(created_at__date__gte=data["date_from"])
            if data["date_to"]:
                entries = entries.filter(created_at__date__lte=data["date_to"])
        page, query = paginate(self.request, entries, AUDIT_PAGE_SIZE)
        return super().get_context_data(form=form, page=page, query=query, **kwargs)


# --- categories (section 1.9, decision 16) -------------------------------------------------


class CategoryListView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/categories.html"

    def get_context_data(self, **kwargs):
        kwargs.setdefault("form", CategoryForm())
        categories = VulnerabilityCategory.objects.annotate(report_count=Count("reports")).order_by(
            "sort_order", "name"
        )
        return super().get_context_data(categories=categories, **kwargs)

    def post(self, request, *args, **kwargs):
        form = CategoryForm(request.POST)
        if form.is_valid():
            try:
                program_services.create_category(request.user, request=request, **form.cleaned_data)
            except ValidationError as error:
                for field, field_messages in error.message_dict.items():
                    for message in field_messages:
                        form.add_error(field if field in form.fields else None, message)
            else:
                messages.success(request, "Category added.")
                return redirect("platform_admin:categories")
        return self.render_to_response(self.get_context_data(form=form))


class CategoryDetailView(AdminRequiredMixin, TemplateView):
    template_name = "platform_admin/category_detail.html"

    @cached_property
    def category(self):
        return get_object_or_404(VulnerabilityCategory, pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        used = program_services.category_is_used(self.category)
        kwargs.setdefault("form", CategoryForm(instance=self.category, locked=used))
        return super().get_context_data(category=self.category, used=used, **kwargs)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        try:
            if action in ("retire", "reactivate"):
                program_services.set_category_active(
                    request.user, self.category, active=action == "reactivate", request=request
                )
                messages.success(
                    request, "Category retired." if action == "retire" else "Category reactivated."
                )
                return redirect("platform_admin:category", pk=self.category.pk)
            used = program_services.category_is_used(self.category)
            form = CategoryForm(request.POST, instance=self.category, locked=used)
            if not form.is_valid():
                return self.render_to_response(self.get_context_data(form=form))
            _, changed = program_services.update_category(
                request.user, self.category, request=request, **form.cleaned_data
            )
            messages.success(request, "Category saved." if changed else "No changes to save.")
        except ValidationError as error:
            show_errors(request, error)
        return redirect("platform_admin:category", pk=self.category.pk)
