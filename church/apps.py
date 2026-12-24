from django.apps import AppConfig


class ChurchConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "church"
    verbose_name = "Church website"

    def ready(self):
        from . import signals  # noqa: F401
