from django.urls import path

from . import views

app_name = "journey"

urlpatterns = [
    path("journey/", views.MapView.as_view(), name="home"),
    path("journey/case/<slug:chapter>/<slug:case>/", views.CaseView.as_view(), name="case"),
    path("journey/writeup/<slug:key>/", views.WriteupView.as_view(), name="writeup"),
    path("journey/milestones/", views.GalleryView.as_view(), name="milestones"),
    path("journey/settings/", views.SettingsView.as_view(), name="settings"),
    path("journey/reset/", views.ResetView.as_view(), name="reset"),
    path("platform/journey/", views.MetricsView.as_view(), name="admin_metrics"),
]
