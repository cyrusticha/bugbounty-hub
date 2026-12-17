from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect
from django.views.generic import FormView, TemplateView

from core.permissions import OrgOwnerRequiredMixin, is_platform_admin, owned_organization

from .forms import OrganizationForm
from .services import create_organization, update_organization


class OrganizationCreateView(LoginRequiredMixin, FormView):
    template_name = "organizations/create.html"
    form_class = OrganizationForm

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            if is_platform_admin(request.user):
                raise PermissionDenied
            if owned_organization(request.user) is not None:
                messages.info(request, "You already own an organization.")
                return redirect("organizations:overview")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        try:
            create_organization(self.request.user, **form.cleaned_data, request=self.request)
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        messages.success(self.request, "Your organization has been created.")
        return redirect("organizations:overview")


class OrganizationOverviewView(OrgOwnerRequiredMixin, TemplateView):
    template_name = "organizations/overview.html"

    def get_context_data(self, **kwargs):
        from dashboards.views import organization_dashboard  # dashboards depends on organizations

        return super().get_context_data(
            organization=self.organization, **organization_dashboard(self.organization), **kwargs
        )


class OrganizationProfileView(OrgOwnerRequiredMixin, FormView):
    template_name = "organizations/profile.html"
    form_class = OrganizationForm

    def get_form_kwargs(self):
        # The form edits the signed-in user's own organization, never one named in the request.
        return {**super().get_form_kwargs(), "instance": self.organization}

    def form_valid(self, form):
        try:
            _, changed = update_organization(
                self.request.user, self.organization, **form.cleaned_data, request=self.request
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        if changed:
            messages.success(self.request, "Organization profile saved.")
        else:
            messages.info(self.request, "No changes to save.")
        return redirect("organizations:profile")
