from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.generic import FormView, UpdateView

from audit.models import AuditLog
from audit.services import client_ip, record_event

from .forms import EmailAuthenticationForm, ProfileForm, RegistrationForm, StyledPasswordChangeForm


def registration_limited(request):
    """True when this IP address already created REGISTRATION_LIMIT accounts in
    the last REGISTRATION_WINDOW. Counted from the audit log's
    account.registered entries (FR-ADMIN-05 keeps the address on each)."""
    ip = client_ip(request)
    if ip is None:
        return False
    since = timezone.now() - settings.REGISTRATION_WINDOW
    recent = AuditLog.objects.filter(action="account.registered", ip_address=ip, created_at__gte=since)
    return recent.count() >= settings.REGISTRATION_LIMIT


class RegisterView(FormView):
    template_name = "accounts/register.html"
    form_class = RegistrationForm
    success_url = reverse_lazy("core:home")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("core:home")
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if registration_limited(request):
            record_event(
                "account.registration_limited",
                summary="Registration refused: too many new accounts from this address",
                request=request,
            )
            return render(request, "accounts/registration_limited.html", status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.save()
        record_event(
            "account.registered", actor=user, target=user, summary="Account registered", request=self.request
        )
        login(self.request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(self.request, "Welcome! Your account has been created.")
        return super().form_valid(form)


class SignInView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = EmailAuthenticationForm
    redirect_authenticated_user = True


class SignOutView(auth_views.LogoutView):
    """POST only (Django's LogoutView refuses GET)."""


class ProfileView(LoginRequiredMixin, UpdateView):
    template_name = "accounts/profile.html"
    form_class = ProfileForm
    success_url = reverse_lazy("accounts:profile")

    def get_object(self, queryset=None):
        # Always the signed-in user; never an ID from the URL.
        return self.request.user

    def form_valid(self, form):
        response = super().form_valid(form)
        record_event(
            "account.profile_updated",
            actor=self.request.user,
            target=self.request.user,
            summary="Profile updated",
            request=self.request,
        )
        messages.success(self.request, "Your profile has been saved.")
        return response


class PasswordChangeView(auth_views.PasswordChangeView):
    """Login required by Django's view; keeps the current session signed in."""

    template_name = "accounts/password_change.html"
    form_class = StyledPasswordChangeForm
    success_url = reverse_lazy("accounts:profile")

    def form_valid(self, form):
        response = super().form_valid(form)
        if self.request.user.must_change_password:
            self.request.user.must_change_password = False
            self.request.user.save(update_fields=["must_change_password"])
        record_event(
            "auth.password_changed",
            actor=self.request.user,
            target=self.request.user,
            summary="Password changed",
            request=self.request,
        )
        messages.success(self.request, "Your password has been changed.")
        return response
