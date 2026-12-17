"""Program pages.

Owner pages (/org/programs/...) use OrgOwnerRequiredMixin: the organization
comes from the signed-in user, never from the address. Programs and assets are
looked up only within that organization, so another organization's slug or
asset ID gives 404.

Public pages (/programs/...) show only programs anyone may see: Published and
Paused in the directory; Published, Paused and Closed on their own page;
never Draft or suspended programs (404).
"""

from functools import cached_property

from django.contrib import messages
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import FormView, TemplateView

from core.permissions import OrgOwnerRequiredMixin

from . import services
from .forms import DirectoryFilterForm, ProgramDetailsForm, ProgramRulesForm, RewardsForm, ScopeAssetForm
from .models import Program, ProgramStatus, RewardTier, ScopeAsset

SAVED = "Changes saved."
NO_CHANGES = "No changes to save."
DIRECTORY_PAGE_SIZE = 20


def add_service_errors(form, error):
    """Show a service's ValidationError on the form, by field where possible."""
    if hasattr(error, "error_dict"):
        for field, messages_ in error.message_dict.items():
            target = field if field in form.fields and field != NON_FIELD_ERRORS else None
            for message in messages_:
                form.add_error(target, message)
    else:
        form.add_error(None, error)


def saved_message(request, changed, program, revision_before):
    if not changed:
        messages.info(request, NO_CHANGES)
    elif program.current_revision != revision_before:
        messages.success(request, f"Changes saved as revision {program.current_revision}.")
    else:
        messages.success(request, SAVED)


def sorted_tiers(program):
    order = RewardTier.SEVERITY_ORDER
    return sorted(program.reward_tiers.all(), key=lambda tier: order.index(tier.severity))


def program_page_context(program):
    """What the public program page and the owner preview both show."""
    active = program.assets.filter(is_retired=False)
    return {
        "program": program,
        "in_scope_assets": active.filter(in_scope=True).order_by("created_at", "id"),
        "out_of_scope_assets": active.filter(in_scope=False).order_by("created_at", "id"),
        "tiers": sorted_tiers(program),
    }


# --- owner pages -------------------------------------------------------------


class ProgramMixin(OrgOwnerRequiredMixin):
    """Loads the program from the user's own organization by slug."""

    tab = None

    @cached_property
    def program(self):
        return get_object_or_404(Program, organization=self.organization, slug=self.kwargs["slug"])

    @property
    def editable(self):
        return self.program.status != ProgramStatus.CLOSED

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            organization=self.organization,
            program=self.program,
            editable=self.editable,
            tab=self.tab,
            **kwargs,
        )

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if not self.editable:
            for field in form.fields.values():
                field.disabled = True
        return form

    def run(self, form, func, *args, **kwargs):
        """Call a service; on a ValidationError return the re-rendered form."""
        try:
            return func(*args, **kwargs), None
        except ValidationError as error:
            add_service_errors(form, error)
            return None, self.form_invalid(form)


class ProgramListView(OrgOwnerRequiredMixin, TemplateView):
    template_name = "programs/manage/list.html"

    def get_context_data(self, **kwargs):
        programs = self.organization.programs.order_by("-created_at", "-id")
        return super().get_context_data(organization=self.organization, programs=programs, **kwargs)


class ProgramCreateView(OrgOwnerRequiredMixin, FormView):
    template_name = "programs/manage/create.html"
    form_class = ProgramDetailsForm

    def get_context_data(self, **kwargs):
        return super().get_context_data(organization=self.organization, **kwargs)

    def form_valid(self, form):
        try:
            program = services.create_program(self.request.user, **form.cleaned_data, request=self.request)
        except ValidationError as error:
            add_service_errors(form, error)
            return self.form_invalid(form)
        messages.success(self.request, "Draft program created. Add its rules, scope and rewards next.")
        return redirect("programs:edit_rules", slug=program.slug)


class ProgramDetailsView(ProgramMixin, FormView):
    template_name = "programs/manage/details.html"
    form_class = ProgramDetailsForm
    tab = "details"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "instance": self.program}

    def form_valid(self, form):
        result, invalid = self.run(
            form, services.update_details, self.request.user, self.program, **form.cleaned_data
        )
        if invalid:
            return invalid
        program, changed = result
        messages.success(self.request, SAVED) if changed else messages.info(self.request, NO_CHANGES)
        return redirect("programs:edit_details", slug=program.slug)  # the slug may have changed (D2)


class ProgramRulesView(ProgramMixin, FormView):
    template_name = "programs/manage/rules.html"
    form_class = ProgramRulesForm
    tab = "rules"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "instance": self.program}

    def form_valid(self, form):
        before = self.program.current_revision
        result, invalid = self.run(
            form, services.update_rules, self.request.user, self.program, **form.cleaned_data
        )
        if invalid:
            return invalid
        saved_message(self.request, result[1], result[0], before)
        return redirect("programs:edit_rules", slug=self.program.slug)


class ProgramScopeView(ProgramMixin, FormView):
    """Lists the assets and adds new ones."""

    template_name = "programs/manage/scope.html"
    form_class = ScopeAssetForm
    tab = "scope"

    def get_context_data(self, **kwargs):
        assets = self.program.assets.order_by("is_retired", "-in_scope", "created_at", "id")
        return super().get_context_data(assets=assets, **kwargs)

    def form_valid(self, form):
        before = self.program.current_revision
        asset, invalid = self.run(
            form, services.add_asset, self.request.user, self.program, **form.cleaned_data
        )
        if invalid:
            return invalid
        saved_message(self.request, True, asset.program, before)
        return redirect("programs:edit_scope", slug=self.program.slug)


class AssetMixin(ProgramMixin):
    tab = "scope"

    @cached_property
    def asset(self):
        # Only this program's active assets: retired assets are never editable (D14).
        return get_object_or_404(
            ScopeAsset, pk=self.kwargs["asset_id"], program=self.program, is_retired=False
        )

    def get_context_data(self, **kwargs):
        return super().get_context_data(asset=self.asset, **kwargs)


class AssetEditView(AssetMixin, FormView):
    template_name = "programs/manage/asset_form.html"
    form_class = ScopeAssetForm

    def get_form_kwargs(self):
        locked = services.asset_is_referenced(self.asset)
        return {**super().get_form_kwargs(), "instance": self.asset, "locked": locked}

    def form_valid(self, form):
        before = self.program.current_revision
        result, invalid = self.run(
            form, services.update_asset, self.request.user, self.asset, **form.cleaned_data
        )
        if invalid:
            return invalid
        saved_message(self.request, result[1], result[0].program, before)
        return redirect("programs:edit_scope", slug=self.program.slug)


class AssetActionView(AssetMixin, TemplateView):
    """Confirmation page (GET) and action (POST) for deleting or retiring."""

    service_name = ""  # looked up on the services module at call time
    success = ""

    def post(self, request, *args, **kwargs):
        try:
            getattr(services, self.service_name)(request.user, self.asset)
        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)
            return redirect("programs:edit_scope", slug=self.program.slug)
        messages.success(request, self.success)
        return redirect("programs:edit_scope", slug=self.program.slug)


class AssetDeleteView(AssetActionView):
    template_name = "programs/manage/asset_delete.html"
    service_name = "delete_asset"
    success = "Asset deleted."


class AssetRetireView(AssetActionView):
    template_name = "programs/manage/asset_retire.html"
    service_name = "retire_asset"
    success = "Asset retired permanently. A new revision was saved."


class ProgramRewardsView(ProgramMixin, FormView):
    template_name = "programs/manage/rewards.html"
    form_class = RewardsForm
    tab = "rewards"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "program": self.program}

    def get_context_data(self, **kwargs):
        return super().get_context_data(tiers=sorted_tiers(self.program), **kwargs)

    def form_valid(self, form):
        data = form.cleaned_data
        before = self.program.current_revision
        result, invalid = self.run(
            form,
            services.update_rewards,
            self.request.user,
            self.program,
            currency=data["reward_currency"],
            reward_terms=data["reward_terms"],
            tiers=data["tiers"],
        )
        if invalid:
            return invalid
        saved_message(self.request, result[1], result[0], before)
        return redirect("programs:edit_rewards", slug=self.program.slug)


class ProgramStatusView(ProgramMixin, TemplateView):
    """Publish checklist, status actions and revision history."""

    template_name = "programs/manage/status.html"
    tab = "status"

    def get_context_data(self, **kwargs):
        program = self.program
        actions = []
        if program.is_draft:
            actions.append(("publish", "Publish program", "btn-primary"))
        if ProgramStatus.PAUSED in services.TRANSITIONS.get(program.status, ()):
            actions.append(("paused", "Pause program", "btn-outline-warning"))
        if program.status == ProgramStatus.PAUSED:
            actions.append(("published", "Resume program", "btn-primary"))
        return super().get_context_data(
            checklist=services.publish_checklist(program),
            actions=actions,
            can_close=ProgramStatus.CLOSED in services.TRANSITIONS.get(program.status, ()),
            revisions=program.revisions.select_related("created_by").order_by("-number"),
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action", "")
        expected = request.POST.get("expected_status", "")
        try:
            if action == "publish":
                services.publish(request.user, self.program, expected_status=expected, request=request)
                messages.success(request, "Program published. It is now listed in the program directory.")
            elif action == ProgramStatus.CLOSED and request.POST.get("confirm_close") != "yes":
                raise ValidationError("Tick the box to confirm that closing is permanent.")
            elif action in (ProgramStatus.PAUSED, ProgramStatus.PUBLISHED, ProgramStatus.CLOSED):
                program = services.change_status(
                    request.user, self.program, new_status=action, expected_status=expected, request=request
                )
                messages.success(request, f"Program is now {program.get_status_display()}.")
            else:
                raise ValidationError("Unknown action.")
        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)
        return redirect("programs:edit_status", slug=self.program.slug)


class ProgramPreviewView(ProgramMixin, TemplateView):
    """The program page as researchers will see it, for any status (D10)."""

    template_name = "programs/public/detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(program_page_context(self.program), preview=True)
        return context


class ProgramDeleteView(ProgramMixin, TemplateView):
    template_name = "programs/manage/delete.html"

    def post(self, request, *args, **kwargs):
        try:
            services.delete_program(request.user, self.program, request=request)
        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)
            return redirect("programs:edit_details", slug=self.program.slug)
        messages.success(request, "Draft program deleted.")
        return redirect("programs:manage")


# --- public pages ------------------------------------------------------------


# Active in-scope assets, counted in the same query as the program list.
IN_SCOPE_COUNT = Count("assets", filter=Q(assets__in_scope=True, assets__is_retired=False), distinct=True)


def visible_programs():
    """Programs anyone may open: not Draft, not suspended, organization not suspended."""
    return Program.objects.exclude(status=ProgramStatus.DRAFT).filter(
        is_suspended=False, organization__is_suspended=False
    )


class DirectoryView(TemplateView):
    """FR-PROG-06: browse, search and filter Published and Paused programs."""

    template_name = "programs/public/directory.html"

    def get_context_data(self, **kwargs):
        form = DirectoryFilterForm(self.request.GET or None)
        programs = (
            visible_programs()
            .filter(status__in=[ProgramStatus.PUBLISHED, ProgramStatus.PAUSED])
            .select_related("organization")
            .annotate(
                top_reward_minor=Max("reward_tiers__max_amount_minor"),
                in_scope_count=IN_SCOPE_COUNT,
            )
        )
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["q"]:
                programs = programs.filter(
                    Q(title__icontains=data["q"])
                    | Q(summary__icontains=data["q"])
                    | Q(organization__name__icontains=data["q"])
                )
            if data["asset_type"]:
                matching = ScopeAsset.objects.filter(
                    asset_type=data["asset_type"], in_scope=True, is_retired=False
                ).values("program_id")
                programs = programs.filter(pk__in=matching)
            if data["currency"]:
                programs = programs.filter(reward_currency=data["currency"])
            if data["rewards"] == "yes":
                programs = programs.filter(top_reward_minor__isnull=False)
            elif data["rewards"] == "no":
                programs = programs.filter(top_reward_minor__isnull=True)
            if data["min_reward_minor"] is not None:
                programs = programs.filter(top_reward_minor__gte=data["min_reward_minor"])
        # "published" sorts after "paused", so -status lists open programs first.
        programs = programs.order_by("-status", "-published_at", "-id")
        page = Paginator(programs, DIRECTORY_PAGE_SIZE).get_page(self.request.GET.get("page"))
        query = self.request.GET.copy()
        query.pop("page", None)
        return super().get_context_data(form=form, page=page, query=query.urlencode(), **kwargs)


class ProgramPublicView(TemplateView):
    """FR-PROG-07: the program page. Closed programs stay readable with a banner (D7)."""

    template_name = "programs/public/detail.html"

    def get_context_data(self, **kwargs):
        program = get_object_or_404(
            visible_programs().select_related("organization"), slug=self.kwargs["slug"]
        )
        context = super().get_context_data(**kwargs)
        context.update(program_page_context(program), preview=False)
        from dashboards.metrics import median_first_response
        from reports.services import reporting_refusal  # reports depends on programs, not the reverse

        user = self.request.user
        context["report_refusal"] = reporting_refusal(user, program) if user.is_authenticated else None
        context["median_first_response"] = median_first_response(program)  # FR-METRIC-02
        return context
