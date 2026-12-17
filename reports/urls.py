from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    # Researcher
    path("programs/<slug:slug>/report/", views.ReportCreateView.as_view(), name="create"),
    path("reports/", views.MyReportsView.as_view(), name="mine"),
    path("reports/drafts/<int:pk>/edit/", views.DraftEditView.as_view(), name="edit_draft"),
    path("reports/drafts/<int:pk>/delete/", views.DraftDeleteView.as_view(), name="delete_draft"),
    path("reports/<slug:reference>/", views.ReportDetailView.as_view(), name="detail"),
    path("reports/<slug:reference>/dispute/", views.DisputeCreateView.as_view(), name="dispute"),
    # Organization owner
    path("org/triage/", views.TriageQueueView.as_view(), name="triage"),
    path("org/triage/<slug:reference>/", views.TriageDetailView.as_view(), name="triage_detail"),
    # Administrator
    path("platform/disputes/", views.AdminDisputeListView.as_view(), name="admin_disputes"),
    path("platform/disputes/<int:pk>/", views.AdminDisputeDetailView.as_view(), name="admin_dispute"),
]
