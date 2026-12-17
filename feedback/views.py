from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils.functional import cached_property
from django.views.generic import TemplateView

from core.permissions import OrgOwnerRequiredMixin, is_platform_admin
from reports.models import Report

from . import notifications, reminders, services
from .forms import DeleteTemplateForm, ReminderForm, TemplateForm, ThanksForm
from .models import ReasonTemplate
from .outcomes import STARTERS, STARTERS_BY_KEY
from .practice import practice_case


def add_errors(form, error):
    if hasattr(error, "error_dict"):
        for field, errors in error.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, error.messages)


class EnabledMixin:
    """404 for everyone while FEEDBACK_ENABLED is off. Runs before any other
    check, so a switched-off feature reveals nothing."""

    def dispatch(self, request, *args, **kwargs):
        if not services.is_enabled():
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class MemberMixin(EnabledMixin, LoginRequiredMixin):
    """Researchers and organization owners; administrators get 403."""

    def dispatch(self, request, *args, **kwargs):
        if not services.is_enabled():
            raise Http404
        if request.user.is_authenticated and is_platform_admin(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class NotificationsView(MemberMixin, TemplateView):
    template_name = "feedback/notifications.html"

    def get_context_data(self, **kwargs):
        items = notifications.recent(self.request.user)
        return super().get_context_data(
            items=items, new_count=sum(1 for item in items if item.is_new), **kwargs
        )

    def post(self, request, *args, **kwargs):
        notifications.mark_all_read(request.user)
        messages.success(request, "All notifications marked as read.")
        return redirect("feedback:notifications")


class RemindersView(MemberMixin, TemplateView):
    """Optional practice reminders: off by default, in-app only."""

    template_name = "feedback/reminders.html"

    def form(self, data=None):
        pref = reminders.preference(self.request.user)
        initial = {"enabled": bool(pref and pref.enabled), "interval_days": pref.interval_days if pref else 7}
        return ReminderForm(data, initial=initial)

    def get_context_data(self, **kwargs):
        kwargs.setdefault("form", self.form())
        return super().get_context_data(available=reminders.can_use(self.request.user), **kwargs)

    def post(self, request, *args, **kwargs):
        if not reminders.can_use(request.user):
            raise PermissionDenied
        form = self.form(request.POST)
        if form.is_valid():
            try:
                _, changed = reminders.set_preference(
                    request.user,
                    enabled=form.cleaned_data["enabled"],
                    interval_days=form.cleaned_data["interval_days"],
                    request=request,
                )
                if changed:
                    messages.success(
                        request,
                        "Practice reminders are on."
                        if form.cleaned_data["enabled"]
                        else "Practice reminders are off.",
                    )
                return redirect("feedback:reminders")
            except ValidationError as error:
                add_errors(form, error)
        return self.render_to_response(self.get_context_data(form=form))


class OutcomesView(MemberMixin, TemplateView):
    template_name = "feedback/outcomes.html"

    def get_context_data(self, **kwargs):
        user = self.request.user
        entries = [
            (outcome, practice_case(user, outcome.practice_key)) for outcome in services.outcomes(user)
        ]
        return super().get_context_data(entries=entries, **kwargs)


class OwnerMixin(EnabledMixin, OrgOwnerRequiredMixin):
    pass


class TemplateListView(OwnerMixin, TemplateView):
    template_name = "feedback/templates_list.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            organization=self.organization,
            templates=services.templates_for(self.organization),
            starters=STARTERS,
            limit=ReasonTemplate.MAX_PER_ORGANIZATION,
            **kwargs,
        )


class TemplateEditView(OwnerMixin, TemplateView):
    """Create (no pk) or edit a template. ?starter=<key> pre-fills a new one."""

    template_name = "feedback/template_form.html"

    @cached_property
    def template(self):
        if "pk" not in self.kwargs:
            return None
        return get_object_or_404(services.templates_for(self.organization), pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        if "form" not in kwargs:
            initial = {}
            if self.template is not None:
                initial = {
                    "status": self.template.status,
                    "title": self.template.title,
                    "body": self.template.body,
                }
            elif self.request.GET.get("starter") in STARTERS_BY_KEY:
                status, title, body = STARTERS_BY_KEY[self.request.GET["starter"]]
                initial = {"status": status, "title": title, "body": body}
            kwargs["form"] = TemplateForm(initial=initial)
        return super().get_context_data(template=self.template, **kwargs)

    def post(self, request, *args, **kwargs):
        form = TemplateForm(request.POST)
        if form.is_valid():
            try:
                if self.template is None:
                    services.create_template(
                        request.user, self.organization, request=request, **form.cleaned_data
                    )
                    messages.success(request, "Template created.")
                else:
                    services.update_template(
                        request.user, self.template, request=request, **form.cleaned_data
                    )
                    messages.success(request, "Template saved.")
                return redirect("feedback:templates")
            except ValidationError as error:
                add_errors(form, error)
        return self.render_to_response(self.get_context_data(form=form))


class TemplateDeleteView(OwnerMixin, TemplateView):
    template_name = "feedback/template_delete.html"

    @cached_property
    def template(self):
        return get_object_or_404(services.templates_for(self.organization), pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        kwargs.setdefault("form", DeleteTemplateForm())
        return super().get_context_data(template=self.template, **kwargs)

    def post(self, request, *args, **kwargs):
        form = DeleteTemplateForm(request.POST)
        if form.is_valid():
            services.delete_template(request.user, self.template, request=request)
            messages.success(request, "Template deleted.")
            return redirect("feedback:templates")
        return self.render_to_response(self.get_context_data(form=form))


class ThanksView(OwnerMixin, TemplateView):
    """Send the optional thank-you note for one report of this organization."""

    template_name = "feedback/thanks_form.html"

    @cached_property
    def report(self):
        reports = Report.objects.for_organizations([self.organization.pk]).select_related(
            "program", "researcher"
        )
        return get_object_or_404(reports, reference=self.kwargs["reference"])

    def get_context_data(self, **kwargs):
        kwargs.setdefault("form", ThanksForm())
        return super().get_context_data(
            report=self.report, can_thank=services.can_thank(self.request.user, self.report), **kwargs
        )

    def post(self, request, *args, **kwargs):
        form = ThanksForm(request.POST)
        if form.is_valid():
            try:
                services.send_thanks(
                    request.user, self.report, body=form.cleaned_data["body"], request=request
                )
                messages.success(request, "Thank-you note sent. Only the researcher sees it.")
                return redirect("reports:triage_detail", reference=self.report.reference)
            except ValidationError as error:
                add_errors(form, error)
        return self.render_to_response(self.get_context_data(form=form))
