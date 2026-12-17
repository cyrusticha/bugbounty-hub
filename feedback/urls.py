from django.urls import path

from . import views

app_name = "feedback"

urlpatterns = [
    path("notifications/", views.NotificationsView.as_view(), name="notifications"),
    path("notifications/reminders/", views.RemindersView.as_view(), name="reminders"),
    path("outcomes/", views.OutcomesView.as_view(), name="outcomes"),
    # Organization owner. The organization always comes from the signed-in user.
    path("org/templates/", views.TemplateListView.as_view(), name="templates"),
    path("org/templates/new/", views.TemplateEditView.as_view(), name="template_create"),
    path("org/templates/<int:pk>/edit/", views.TemplateEditView.as_view(), name="template_edit"),
    path("org/templates/<int:pk>/delete/", views.TemplateDeleteView.as_view(), name="template_delete"),
    path("org/triage/<slug:reference>/thanks/", views.ThanksView.as_view(), name="thanks"),
]
