from django.urls import path

from . import views

app_name = "platform_admin"

# The administrator area. /platform/ itself is the dashboard (dashboards app)
# and /platform/disputes/ is in the reports app.
urlpatterns = [
    path("platform/users/", views.UserListView.as_view(), name="users"),
    path("platform/users/<int:pk>/", views.UserDetailView.as_view(), name="user"),
    path("platform/organizations/", views.OrganizationListView.as_view(), name="organizations"),
    path("platform/organizations/<int:pk>/", views.OrganizationDetailView.as_view(), name="organization"),
    path("platform/programs/", views.ProgramListView.as_view(), name="programs"),
    path("platform/programs/<int:pk>/", views.ProgramDetailView.as_view(), name="program"),
    path("platform/reports/", views.ReportListView.as_view(), name="reports"),
    path("platform/reports/<slug:reference>/", views.ReportDetailView.as_view(), name="report"),
    path("platform/audit/", views.AuditLogView.as_view(), name="audit"),
    path("platform/categories/", views.CategoryListView.as_view(), name="categories"),
    path("platform/categories/<int:pk>/", views.CategoryDetailView.as_view(), name="category"),
]
