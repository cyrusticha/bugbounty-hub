from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.HomeView.as_view(), name="home"),
    path("csp-report/", views.csp_report, name="csp_report"),
]
