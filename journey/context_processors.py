from functools import cached_property

from django.conf import settings

from core.permissions import is_platform_admin


class JourneyNav:
    """What the navigation shows for the Journey. Lazy: the preference is
    only read when a template asks for `visible`."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def visible(self):
        """Switched on, a researcher account, and not hidden by the user."""
        from .services import is_visible

        return bool(settings.JOURNEY_ENABLED and self.user is not None and is_visible(self.user))

    @cached_property
    def can_use(self):
        from .services import can_use

        return bool(settings.JOURNEY_ENABLED and self.user is not None and can_use(self.user))

    @property
    def admin(self):
        return bool(settings.JOURNEY_ENABLED and self.user is not None and is_platform_admin(self.user))


def journey(request):
    return {"journey_nav": JourneyNav(getattr(request, "user", None))}
