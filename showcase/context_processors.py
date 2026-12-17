from django.conf import settings

from core.permissions import is_platform_admin


class ShowcaseNav:
    def __init__(self, user):
        self.user = user

    @property
    def researcher(self):
        user = self.user
        return bool(
            settings.SHOWCASE_ENABLED
            and user is not None
            and user.is_authenticated
            and not is_platform_admin(user)
        )

    @property
    def admin(self):
        user = self.user
        return bool(
            settings.SHOWCASE_ENABLED
            and user is not None
            and user.is_authenticated
            and is_platform_admin(user)
        )


def showcase(request):
    return {"showcase_nav": ShowcaseNav(getattr(request, "user", None))}
