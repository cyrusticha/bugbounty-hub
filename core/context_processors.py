from functools import cached_property

from .permissions import is_platform_admin, owned_organization


class OrganizationNav:
    """What the Organization part of the navigation shows.

    Lazy: the database is only queried when a template reads a property.
    """

    def __init__(self, user):
        self.user = user

    @cached_property
    def organization(self):
        if not self.user.is_authenticated or is_platform_admin(self.user):
            return None
        return owned_organization(self.user)

    @cached_property
    def can_create(self):
        return self.user.is_authenticated and not is_platform_admin(self.user) and self.organization is None


def navigation(request):
    user = getattr(request, "user", None)
    if user is None:
        return {}
    return {"org_nav": OrganizationNav(user)}
