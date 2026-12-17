from django.urls import path

from . import views

app_name = "programs"

# Owner pages. The organization is always the signed-in user's own; programs
# and assets are looked up only inside it.
urlpatterns = [
    path("org/programs/", views.ProgramListView.as_view(), name="manage"),
    path("org/programs/new/", views.ProgramCreateView.as_view(), name="create"),
    path("org/programs/<slug:slug>/edit/", views.ProgramDetailsView.as_view(), name="edit_details"),
    path("org/programs/<slug:slug>/edit/rules/", views.ProgramRulesView.as_view(), name="edit_rules"),
    path("org/programs/<slug:slug>/edit/scope/", views.ProgramScopeView.as_view(), name="edit_scope"),
    path(
        "org/programs/<slug:slug>/edit/scope/<int:asset_id>/",
        views.AssetEditView.as_view(),
        name="edit_asset",
    ),
    path(
        "org/programs/<slug:slug>/edit/scope/<int:asset_id>/delete/",
        views.AssetDeleteView.as_view(),
        name="delete_asset",
    ),
    path("org/programs/<slug:slug>/edit/rewards/", views.ProgramRewardsView.as_view(), name="edit_rewards"),
    path("org/programs/<slug:slug>/delete/", views.ProgramDeleteView.as_view(), name="delete"),
    path("org/programs/<slug:slug>/edit/status/", views.ProgramStatusView.as_view(), name="edit_status"),
    path("org/programs/<slug:slug>/preview/", views.ProgramPreviewView.as_view(), name="preview"),
    path(
        "org/programs/<slug:slug>/edit/scope/<int:asset_id>/retire/",
        views.AssetRetireView.as_view(),
        name="retire_asset",
    ),
    # Public pages: anyone, signed in or not.
    path("programs/", views.DirectoryView.as_view(), name="directory"),
    path("programs/<slug:slug>/", views.ProgramPublicView.as_view(), name="detail"),
]
