"""Execução de trabalho fora do caminho crítico da requisição/handler do bot.

O projeto ainda não possui fila assíncrona (Celery, RQ, Django-Q...). Para não bloquear
a resposta imediata do Telegram, tarefas leves rodam em uma thread própria. A função
``run_background`` concentra esse detalhe: quando o projeto ganhar um broker, basta
trocar a implementação aqui (ou apontar para ``delay()`` da task equivalente).

Defina ``INBOX_TASKS_EAGER=true`` (ou ``settings.INBOX_TASKS_EAGER``) para executar de
forma síncrona — usado nos testes e útil em depuração.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.db import connections

logger = logging.getLogger(__name__)


def _eager() -> bool:
    return bool(getattr(settings, "INBOX_TASKS_EAGER", False))


def _run_and_close(func: Callable[..., Any], args: tuple, kwargs: dict) -> None:
    try:
        func(*args, **kwargs)
    except Exception:  # pragma: no cover - salvaguarda da thread
        logger.exception("Falha ao executar tarefa em segundo plano: %s", func.__name__)
    finally:
        connections.close_all()


def run_background(func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    """Executa ``func`` em segundo plano (ou sincronamente em modo eager)."""
    if _eager():
        func(*args, **kwargs)
        return
    thread = threading.Thread(
        target=_run_and_close,
        args=(func, args, kwargs),
        name=f"bg-{func.__name__}",
        daemon=True,
    )
    thread.start()
