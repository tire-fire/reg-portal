from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "core"
    verbose_name = "Portal setup"

    def ready(self):
        from . import signals  # noqa: F401
