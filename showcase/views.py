from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.functional import cached_property
from django.views.generic import TemplateView

from core.permissions import AdminRequiredMixin, OrgOwnerRequiredMixin, is_platform_admin
from reports.models import Report

from . import catalogue, services
from .forms import AwardForm, DirectAwardForm, NominationForm, PublishForm, SelectionForm
from .models import RecognitionAward, RecognitionNomination


def add_errors(form, error):
    if hasattr(error, "error_dict"):
        for name, errors in error.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, error.messages)


class EnabledMixin:
    """404 for everyone while SHOWCASE_ENABLED is off, before any other check."""

    def dispatch(self, request, *args, **kwargs):
        if not services.is_enabled():
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class NoIndexMixin:
    def render_to_response(self, context, **kwargs):
        response = super().render_to_response(context, **kwargs)
        response["X-Robots-Tag"] = "noindex, nofollow"
        response["Referrer-Policy"] = "no-referrer"
        return response


class PublicView(EnabledMixin, NoIndexMixin, TemplateView):
    """The one public page. Shows only what the researcher selected."""

    template_name = "showcase/public.html"

    def get(self, request, *args, **kwargs):
        showcase = services.public_showcase(kwargs["token"])
        if showcase is None:
            raise Http404
        return self.render_to_response(self.get_context_data(showcase=showcase, preview=False))


class ResearcherMixin(EnabledMixin, LoginRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        if not services.is_enabled():
            raise Http404
        if request.user.is_authenticated and is_platform_admin(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class ManageView(ResearcherMixin, TemplateView):
    template_name = "showcase/manage.html"

    def choices(self):
        user = self.request.user
        milestones = [(s.milestone.key, s.milestone.title) for s in services.eligible_milestones(user)]
        awards = [(a.key, catalogue.get(a.key).title) for a in services.active_awards(user)]
        return milestones, awards

    def selection_form(self, data=None):
        profile = services.profile_for(self.request.user)
        milestones, awards = self.choices()
        initial = {
            "public_name": profile.public_name,
            "milestones": profile.milestones,
            "recognitions": profile.recognitions,
        }
        return SelectionForm(data, initial=initial, milestone_choices=milestones, recognition_choices=awards)

    def get_context_data(self, **kwargs):
        user = self.request.user
        profile = services.profile_for(user)
        kwargs.setdefault("form", self.selection_form())
        kwargs.setdefault("publish_form", PublishForm())
        public_url = (
            self.request.build_absolute_uri(reverse("showcase:public", args=[profile.token]))
            if profile.published
            else ""
        )
        return super().get_context_data(
            profile=profile,
            public_url=public_url,
            journey_on=services._journey_on_for(user),
            awards=services.active_awards(user),
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action", "save")
        user = request.user
        if action == "unpublish":
            if services.unpublish(user, request=request):
                messages.success(request, "Your showcase is now private. The old link no longer works.")
            return redirect("showcase:manage")
        if action == "erase":
            services.erase(user, request=request)
            messages.success(request, "Your showcase settings were deleted. Nothing is public.")
            return redirect("showcase:manage")
        if action == "publish":
            form = PublishForm(request.POST)
            if form.is_valid():
                try:
                    services.publish(user, consent=form.cleaned_data["consent"], request=request)
                    messages.success(request, "Your showcase is public. You can unpublish it at any time.")
                    return redirect("showcase:manage")
                except ValidationError as error:
                    add_errors(form, error)
            return self.render_to_response(self.get_context_data(publish_form=form))
        form = self.selection_form(request.POST)
        if form.is_valid():
            try:
                services.save_selection(
                    user,
                    public_name=form.cleaned_data["public_name"],
                    milestones=form.cleaned_data["milestones"],
                    recognitions=form.cleaned_data["recognitions"],
                    request=request,
                )
                messages.success(request, "Showcase choices saved.")
                if request.POST.get("then") == "preview":
                    return redirect("showcase:preview")
                return redirect("showcase:manage")
            except ValidationError as error:
                add_errors(form, error)
        return self.render_to_response(self.get_context_data(form=form))


class PreviewView(ResearcherMixin, NoIndexMixin, TemplateView):
    """Exactly what the public page would show, visible only to its owner."""

    template_name = "showcase/public.html"

    def get_context_data(self, **kwargs):
        profile = services.profile_for(self.request.user)
        return super().get_context_data(
            showcase=services.build(profile), preview=True, profile=profile, **kwargs
        )


class NominateView(EnabledMixin, OrgOwnerRequiredMixin, TemplateView):
    template_name = "showcase/nominate.html"

    @cached_property
    def report(self):
        reports = Report.objects.for_organizations([self.organization.pk]).select_related(
            "program", "researcher"
        )
        return get_object_or_404(reports, reference=self.kwargs["reference"])

    def form(self, data=None):
        return NominationForm(data, choices=catalogue.open_choices(nominable_only=True))

    def get_context_data(self, **kwargs):
        kwargs.setdefault("form", self.form())
        return super().get_context_data(
            report=self.report,
            can_nominate=services.can_nominate(self.request.user, self.report),
            recognitions=[r for r in catalogue.RECOGNITIONS if r.nominable and r.is_open()],
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        form = self.form(request.POST)
        if form.is_valid():
            try:
                services.nominate(
                    request.user,
                    self.report,
                    key=form.cleaned_data["key"],
                    reason=form.cleaned_data["reason"],
                    request=request,
                )
                messages.success(request, "Nomination sent to the platform administrators for review.")
                return redirect("reports:triage_detail", reference=self.report.reference)
            except ValidationError as error:
                add_errors(form, error)
        return self.render_to_response(self.get_context_data(form=form))


class AdminRecognitionView(EnabledMixin, AdminRequiredMixin, TemplateView):
    template_name = "showcase/admin.html"

    def get_context_data(self, **kwargs):
        pending = RecognitionNomination.objects.filter(
            status=RecognitionNomination.Status.PENDING
        ).select_related("researcher", "organization", "report")
        decided = (
            RecognitionNomination.objects.exclude(status=RecognitionNomination.Status.PENDING)
            .select_related("researcher", "organization")
            .order_by("-decided_at")[:20]
        )
        awards = RecognitionAward.objects.select_related("user").order_by("-awarded_at")[:50]
        kwargs.setdefault("direct_form", DirectAwardForm(choices=catalogue.open_choices()))
        kwargs.setdefault("award_forms", {})
        rows = []
        for nomination in pending:
            recognition = catalogue.get(nomination.key)
            form = kwargs["award_forms"].get(nomination.pk) or AwardForm(
                initial={"citation": recognition.description if recognition else ""},
                prefix=f"n{nomination.pk}",
            )
            rows.append((nomination, recognition, form))
        return super().get_context_data(
            pending=rows, decided=decided, awards=awards, catalogue=catalogue.RECOGNITIONS, **kwargs
        )

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action", "")
        admin = request.user
        try:
            if action in ("award", "decline"):
                nomination = get_object_or_404(RecognitionNomination, pk=request.POST.get("nomination"))
                if action == "decline":
                    services.decline(admin, nomination, request=request)
                    messages.success(request, "Nomination declined.")
                    return redirect("showcase:admin")
                form = AwardForm(request.POST, prefix=f"n{nomination.pk}")
                if form.is_valid():
                    try:
                        services.award(
                            admin,
                            nomination.researcher,
                            key=nomination.key,
                            citation=form.cleaned_data["citation"],
                            nomination=nomination,
                            request=request,
                        )
                        messages.success(request, "Recognition awarded.")
                        return redirect("showcase:admin")
                    except ValidationError as error:
                        add_errors(form, error)
                return self.render_to_response(self.get_context_data(award_forms={nomination.pk: form}))
            if action == "revoke":
                granted = get_object_or_404(RecognitionAward, pk=request.POST.get("award"))
                services.revoke(admin, granted, request=request)
                messages.success(request, "Recognition withdrawn. It no longer appears on any showcase.")
                return redirect("showcase:admin")
            if action == "direct":
                form = DirectAwardForm(request.POST, choices=catalogue.open_choices())
                if form.is_valid():
                    researcher = (
                        get_user_model().objects.filter(email__iexact=form.cleaned_data["email"]).first()
                    )
                    try:
                        services.award(
                            admin,
                            researcher,
                            key=form.cleaned_data["key"],
                            citation=form.cleaned_data["citation"],
                            request=request,
                        )
                        messages.success(request, "Recognition awarded.")
                        return redirect("showcase:admin")
                    except ValidationError as error:
                        pairs = (
                            error.message_dict.items()
                            if hasattr(error, "error_dict")
                            else [(None, error.messages)]
                        )
                        for name, errors in pairs:
                            target = "email" if name == "researcher" else name
                            form.add_error(target if target in form.fields else None, errors)
                return self.render_to_response(self.get_context_data(direct_form=form))
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("showcase:admin")
        raise Http404
