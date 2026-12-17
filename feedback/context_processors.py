from functools import cached_property

from . import services


class FeedbackNav:
    """What the navigation shows for the feedback features. Lazy: nothing is
    queried until a template reads `unread`."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def enabled(self):
        return services.can_use(self.user)

    @cached_property
    def unread(self):
        if not self.enabled:
            return 0
        from .notifications import unread_count

        return unread_count(self.user)

    @property
    def unread_label(self):
        return "9+" if self.unread > 9 else str(self.unread)


def feedback(request):
    return {"feedback_nav": FeedbackNav(getattr(request, "user", None))}
