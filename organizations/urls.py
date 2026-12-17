from django.urls import path

from . import views

app_name = "organizations"

# No organization identifier appears in these addresses: the organization is
# always the signed-in user's own.
urlpatterns = [
    path("org/", views.OrganizationOverviewView.as_view(), name="overview"),
    path("org/new/", views.OrganizationCreateView.as_view(), name="create"),
    path("org/profile/", views.OrganizationProfileView.as_view(), name="profile"),
]
