from django.apps import AppConfig


class JourneyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "journey"
    verbose_name = "Researcher Journey"

    def ready(self):
        from . import checks  # noqa: F401  (registers the content system check)
