from django.conf import settings
from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
    path("", include("accounts.urls")),
    path("", include("organizations.urls")),
    path("", include("programs.urls")),
    path("", include("reports.urls")),
    path("", include("dashboards.urls")),
    path("", include("platform_admin.urls")),
    path("", include("journey.urls")),
    path("", include("feedback.urls")),
    path("", include("showcase.urls")),
]

# Django's admin site only exists in development settings, at a non-default address.
if settings.ENABLE_DJANGO_ADMIN and "django.contrib.admin" in settings.INSTALLED_APPS:
    from django.contrib import admin

    urlpatterns.append(path(settings.DJANGO_ADMIN_URL, admin.site.urls))
