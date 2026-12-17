from django.urls import path

from . import views

app_name = "dashboards"

urlpatterns = [
    path("dashboard/", views.ResearcherDashboardView.as_view(), name="researcher"),
    path("platform/", views.PlatformDashboardView.as_view(), name="platform"),
]
