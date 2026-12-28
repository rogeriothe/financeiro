from __future__ import annotations

from django.apps import AppConfig


class AtivosConfig(AppConfig):
    name = "ativos"
    verbose_name = "Ativos"

    def ready(self) -> None:
        from . import signals  # noqa: F401
