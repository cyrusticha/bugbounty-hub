from django.conf import settings
from django.contrib import messages
from django.contrib.auth import SESSION_KEY, get_user_model, logout
from django.shortcuts import redirect
from django.urls import reverse

from audit.services import record_event


class PasswordChangeRequiredMiddleware:
    """Send a user with a temporary password to the password change page until
    they choose their own. Sign-out and static files stay reachable."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.must_change_password:
            allowed = {reverse("accounts:password_change"), reverse("accounts:logout")}
            if request.path not in allowed and not request.path.startswith(settings.STATIC_URL):
                messages.warning(
                    request, "Your password was reset by an administrator. Choose a new password."
                )
                return redirect("accounts:password_change")
        return self.get_response(request)


class ActiveAccountMiddleware:
    """End a signed-in session as soon as its account is no longer active.

    Runs on every request, including public pages, so a suspended or
    deactivated user loses access on their next request without relying on
    login_required. Django's ModelBackend already treats an inactive user as
    anonymous; this middleware also clears the stale session completely and
    records the event. Must come after AuthenticationMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if SESSION_KEY in request.session:
            user = request.user
            if not user.is_authenticated or not user.is_active:
                self._end_session(request)
        return self.get_response(request)

    @staticmethod
    def _end_session(request):
        user_id = request.session.get(SESSION_KEY)
        account = get_user_model().objects.filter(pk=user_id).first()
        logout(request)
        if account is not None and not account.is_active:
            record_event(
                "auth.session_ended_inactive",
                target=account,
                summary="Session ended because the account is inactive",
                request=request,
            )
            messages.info(request, "You have been signed out.")
