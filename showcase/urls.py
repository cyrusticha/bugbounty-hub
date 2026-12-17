from django.urls import path

from . import views

app_name = "showcase"

urlpatterns = [
    # Public, no sign-in. 404 unless published by its owner.
    path("showcase/<str:token>/", views.PublicView.as_view(), name="public"),
    # The researcher's own, private controls.
    path("account/showcase/", views.ManageView.as_view(), name="manage"),
    path("account/showcase/preview/", views.PreviewView.as_view(), name="preview"),
    # Organisation owners: nominate the researcher of one of their reports.
    path("org/triage/<slug:reference>/nominate/", views.NominateView.as_view(), name="nominate"),
    # Platform administrators.
    path("platform/recognition/", views.AdminRecognitionView.as_view(), name="admin"),
]
