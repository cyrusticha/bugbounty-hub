"""Researcher Journey pages. Every page returns 404 while JOURNEY_ENABLED is
off (decision D3), before any sign-in check, so a switched-off Journey is
indistinguishable from a page that does not exist."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect
from django.views.generic import TemplateView

from core.permissions import AdminRequiredMixin, is_platform_admin

from . import services, writeups
from .content import get_content
from .forms import PreferencesForm, ResetForm, WriteupForm
from .models import Celebration

THROTTLED = "That was a lot of answer checks in a short time. Take a breath and try again in a minute."


class JourneyEnabledMixin:
    def dispatch(self, request, *args, **kwargs):
        if not services.is_enabled():
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class ResearcherMixin(LoginRequiredMixin):
    """Signed-in researcher accounts only; administrators get 403.

    A researcher who chose "hide it everywhere" gets 404 on the Journey pages,
    except settings and reset (allow_hidden), which stay reachable from the
    profile page so the choice can be undone and the data controlled.
    """

    allow_hidden = False

    def dispatch(self, request, *args, **kwargs):
        if not services.is_enabled():
            raise Http404
        if request.user.is_authenticated:
            if is_platform_admin(request.user):
                raise PermissionDenied
            if not self.allow_hidden and services.preferences(request.user).hidden:
                raise Http404
        return super().dispatch(request, *args, **kwargs)


class MapView(ResearcherMixin, TemplateView):
    template_name = "journey/map.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            overview=services.overview(self.request.user),
            preference=services.preferences(self.request.user),
            writeup_states=services.writeup_states(self.request.user),
            **kwargs,
        )


class WriteupView(ResearcherMixin, TemplateView):
    """A write-up challenge (Phase 3, F26). The draft is checked and shown back
    to its writer only; it is never stored."""

    template_name = "journey/writeup.html"

    def get_writeup(self):
        writeup = writeups.get_writeups().get(self.kwargs["key"])
        if writeup is None or not writeup.is_published:
            raise Http404
        return writeup

    def get(self, request, *args, **kwargs):
        self.writeup = self.get_writeup()
        return self.render_to_response(self.get_context_data(form=WriteupForm()))

    def post(self, request, *args, **kwargs):
        self.writeup = self.get_writeup()
        form = WriteupForm(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        result = services.check_writeup(request.user, self.writeup, form.cleaned_data, request=request)
        if result.throttled:
            messages.warning(request, THROTTLED)
            response = self.render_to_response(self.get_context_data(form=form))
            response.status_code = 429
            return response
        return self.render_to_response(self.get_context_data(form=form, result=result))

    def get_context_data(self, form, result=None, **kwargs):
        states = services.writeup_states(self.request.user)
        state = next(s for s in states if s[0].key == self.writeup.key)
        hints = {}
        if result:
            for criterion in result.criteria:
                for item in criterion.hints:
                    hints.setdefault(item.section, []).append((criterion.label, item))
        fields = [(form[key], hints.get(key, [])) for key in writeups.SECTION_KEYS]
        position = next(i for i, s in enumerate(states) if s[0].key == self.writeup.key)
        following = states[position + 1 :] + states[:position]
        next_writeup = next((s[0] for s in following if s[1] != "completed"), None)
        return super().get_context_data(
            writeup=self.writeup,
            status=state[1],
            completed_at=state[2],
            form=form,
            fields=fields,
            result=result,
            show_model=bool(result) or state[1] == "completed",
            rubric=writeups.RUBRIC,
            next_writeup=next_writeup,
            celebration=services.preferences(self.request.user).celebration,
            **kwargs,
        )


class CaseView(ResearcherMixin, TemplateView):
    template_name = "journey/case.html"

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        self.case = None

    def get_case(self):
        case = get_content().case(f"{self.kwargs['chapter']}/{self.kwargs['case']}")
        if case is None or not case.is_published:
            raise Http404
        return case

    def get(self, request, *args, **kwargs):
        self.case = self.get_case()
        return self.render_to_response(self.get_context_data())

    def post(self, request, *args, **kwargs):
        self.case = self.get_case()
        answers = {question.id: request.POST.get(f"q-{question.id}", "") for question in self.case.questions}
        result = services.check_answers(request.user, self.case, answers, request=request)
        if result.throttled:
            messages.warning(request, THROTTLED)
            response = self.render_to_response(self.get_context_data(answers=answers))
            response.status_code = 429
            return response
        return self.render_to_response(self.get_context_data(answers=answers, result=result))

    def get_context_data(self, answers=None, result=None, **kwargs):
        user = self.request.user
        overview = services.overview(user)
        state = overview.states[self.case.key]
        ordered = [s for item in overview.chapters for s in item["cases"]]
        index = next(i for i, s in enumerate(ordered) if s.case.key == self.case.key)
        chapter = next(item for item in overview.chapters if item["chapter"].key == self.case.chapter)
        feedback = {item.question.id: item for item in result.feedback} if result else {}
        questions = [
            {
                "question": question,
                "chosen": (answers or {}).get(question.id, ""),
                "feedback": feedback.get(question.id),
            }
            for question in self.case.questions
        ]
        upcoming = ordered[index + 1 :] + ordered[:index]
        next_state = next((s for s in upcoming if not s.is_done), None)
        if next_state is None and index + 1 < len(ordered):
            next_state = ordered[index + 1]
        return super().get_context_data(
            case=self.case,
            chapter=chapter,
            state=state,
            questions=questions,
            result=result,
            position=index + 1,
            total=len(ordered),
            previous=ordered[index - 1] if index > 0 else None,
            next_state=next_state,
            celebration=services.preferences(user).celebration,
            finished=bool(result and result.all_correct)
            or (state.status == "completed" and result is None and self.request.GET.get("practice") != "1"),
            **kwargs,
        )


class GalleryView(ResearcherMixin, TemplateView):
    template_name = "journey/gallery.html"

    def post(self, request, *args, **kwargs):
        key = request.POST.get("milestone", "")
        try:
            if request.POST.get("action") == "unpin":
                services.unpin(request.user, key, request=request)
                messages.success(request, "Goal unpinned.")
            else:
                services.pin(request.user, key, request=request)
                messages.success(request, "Goal pinned to your dashboard.")
        except ValidationError as error:
            messages.error(request, error.messages[0])
        return redirect("journey:milestones")

    def get_context_data(self, **kwargs):
        user = self.request.user
        overview = services.overview(user)
        groups = []
        for kind, title in (
            ("final", "Field Guide seal"),
            ("seal", "Chapter seals"),
            ("stamp", "Case stamps"),
        ):
            items = [state for state in overview.milestones if state.milestone.kind == kind]
            if items:
                groups.append({"kind": kind, "title": title, "items": items})
        return super().get_context_data(
            overview=overview,
            groups=groups,
            pinned_keys=services.preferences(user).pinned,
            max_pinned=services.JourneyPreference.MAX_PINNED,
            history=services.history(user),
            **kwargs,
        )


class SettingsView(ResearcherMixin, TemplateView):
    template_name = "journey/settings.html"
    allow_hidden = True

    def get_form(self):
        preference = services.preferences(self.request.user)
        initial = {"hidden": preference.hidden, "celebration": preference.celebration or Celebration.FULL}
        if self.request.method == "POST":
            return PreferencesForm(self.request.POST, initial=initial)
        return PreferencesForm(initial=initial)

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        _, changed = services.set_preferences(
            request.user,
            hidden=form.cleaned_data["hidden"],
            celebration=form.cleaned_data["celebration"],
            request=request,
        )
        if changed:
            messages.success(request, "Journey settings saved.")
        if form.cleaned_data["hidden"]:
            return redirect("accounts:profile")
        return redirect("journey:settings")

    def get_context_data(self, form=None, **kwargs):
        return super().get_context_data(
            form=form or self.get_form(),
            preference=services.preferences(self.request.user),
            overview=services.overview(self.request.user),
            **kwargs,
        )


class ResetView(ResearcherMixin, TemplateView):
    template_name = "journey/reset.html"
    allow_hidden = True

    def post(self, request, *args, **kwargs):
        form = ResetForm(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        deleted = services.reset_practice(request.user, request=request)
        messages.success(
            request,
            f"Your practice progress was reset ({deleted} record{'s' if deleted != 1 else ''} deleted).",
        )
        return redirect("journey:settings" if services.preferences(request.user).hidden else "journey:home")

    def get_context_data(self, form=None, **kwargs):
        return super().get_context_data(
            form=form or ResetForm(), overview=services.overview(self.request.user), **kwargs
        )


class MetricsView(JourneyEnabledMixin, AdminRequiredMixin, TemplateView):
    """Aggregate counts for administrators (feature F13). No per-user data."""

    template_name = "journey/admin_metrics.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            metrics=services.aggregate_metrics(), pilot=services.pilot_indicators(), **kwargs
        )
