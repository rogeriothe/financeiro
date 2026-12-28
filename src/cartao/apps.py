from __future__ import annotations

from django.apps import AppConfig


class CartaoConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "cartao"
    verbose_name = "Cartões"

    def ready(self) -> None:
        from . import signals  # noqa: F401
