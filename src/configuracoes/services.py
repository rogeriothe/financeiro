"""Preferências da aplicação e execução registrada de tarefas em segundo plano."""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest
from django.utils import timezone

from core.ai import (
    PROVIDERS,
    BaseAIProvider,
    build_provider,
    resolve_provider_name,
)

from .models import AppSettings, BackgroundTask

logger = logging.getLogger(__name__)

PROVIDER_LABELS = {
    "gemini": "Gemini (Google AI)",
    "openai": "OpenAI",
    "anthropic": "Anthropic (Claude)",
}
# O primeiro modelo de cada lista é sempre o padrão definido em ``core.ai``.
EXTRA_MODELS = {
    "gemini": ("gemini-4-hydrogen", "gemini-3.5-flash-lite"),
    "openai": ("gpt-4o", "gpt-4o-mini"),
    "anthropic": ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
}

TASK_HISTORY = 40
# A thread morre com o processo; depois disso a tarefa não vai mais terminar.
TASK_TIMEOUT = timedelta(minutes=30)
TELEGRAM_TOKEN_PATTERN = re.compile(r"\d{5,15}:[A-Za-z0-9_-]{20,100}")


# -- Inteligência artificial ----------------------------------------------------
def provider_models(provider: str) -> list[str]:
    models = [PROVIDERS[provider][0].default_model, *EXTRA_MODELS[provider]]
    env_model = os.getenv("AI_MODEL", "").strip()
    if env_model and resolve_provider_name() == provider and env_model not in models:
        models.append(env_model)
    return models


def _provider_secret(provider: str) -> str:
    return next((os.environ[k] for k in PROVIDERS[provider][1] if os.getenv(k)), "")


def _active_names(config: AppSettings) -> tuple[str, str]:
    if config.ai_provider in PROVIDERS:
        default = PROVIDERS[config.ai_provider][0].default_model
        return config.ai_provider, config.ai_model or default
    name = resolve_provider_name()
    default = PROVIDERS[name][0].default_model if name in PROVIDERS else ""
    return name, os.getenv("AI_MODEL", "").strip() or default


def active_ai(config: AppSettings | None = None) -> dict[str, Any]:
    provider, model = _active_names(config or AppSettings.load())
    return {
        "provider": provider,
        "provider_label": PROVIDER_LABELS.get(provider, provider),
        "model": model,
        "key_configured": provider in PROVIDERS and bool(_provider_secret(provider)),
    }


def build_active_provider() -> BaseAIProvider:
    """Provedor escolhido na tela de configurações ou, na falta dele, no ``.env``."""
    provider, model = _active_names(AppSettings.load())
    return build_provider(provider, model)


# -- Telegram -------------------------------------------------------------------
def telegram_token() -> str:
    return (
        os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or settings.TELEGRAM_BOT_TOKEN
    )


def parse_telegram_ids(raw: str) -> tuple[list[str], list[str]]:
    """Separa IDs numéricos válidos (sem repetição) dos inválidos."""
    valid: dict[str, None] = {}
    invalid = []
    for token in re.split(r"[\s,;]+", raw.strip()):
        if re.fullmatch(r"[0-9]{4,18}", token):
            valid[token] = None
        elif token:
            invalid.append(token)
    return list(valid), invalid


def telegram_allowed_ids(config: AppSettings) -> list[str]:
    raw = config.telegram_allowed_user_ids
    if raw is None:
        raw = os.getenv(
            "TELEGRAM_ALLOWED_USER_IDS", settings.TELEGRAM_ALLOWED_USER_IDS
        )
    return parse_telegram_ids(raw)[0]


def telegram_access() -> set[int]:
    """IDs que o bot deve atender agora; vazio quando a integração está desligada."""
    config = AppSettings.load()
    if not config.telegram_enabled:
        return set()
    return {int(item) for item in telegram_allowed_ids(config)}


def check_telegram_connection(token: str) -> tuple[bool, str]:
    if not token:
        return False, "Nenhum token do bot do Telegram configurado."
    if not TELEGRAM_TOKEN_PATTERN.fullmatch(token):
        return False, "Formato de token inválido. Use o padrão 123456789:ABCdef..."
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310
            bot = json.load(response)["result"]
    except urllib.error.HTTPError as exc:
        return False, f"Telegram recusou a conexão (HTTP {exc.code})."
    except (OSError, ValueError, KeyError):
        # Sem detalhes da exceção: a URL contém o token.
        return False, "Não foi possível alcançar a API do Telegram."
    username = f" (@{bot['username']})" if bot.get("username") else ""
    return True, f"Conexão confirmada com {bot.get('first_name', 'Bot')}{username}."


# -- Tarefas em segundo plano ---------------------------------------------------
def task_mode(config: AppSettings | None = None) -> str:
    config = config or AppSettings.load()
    if config.task_mode:
        return config.task_mode
    eager = getattr(settings, "INBOX_TASKS_EAGER", False)
    return AppSettings.TaskMode.EAGER if eager else AppSettings.TaskMode.ASYNC


def _run_task(task_id: int, func: Callable[[], tuple[str, int]]) -> None:
    record = BackgroundTask.objects.filter(pk=task_id)
    Status = BackgroundTask.Status
    record.update(status=Status.RUNNING, started_at=timezone.now())
    try:
        summary, result_count = func()
    except Exception as exc:  # noqa: BLE001 - toda falha precisa aparecer na tela
        logger.exception("Tarefa %s falhou.", task_id)
        record.update(
            status=Status.FAILED,
            error=(str(exc) or "Erro inesperado ao executar tarefa.")[:400],
            finished_at=timezone.now(),
        )
        return
    record.update(
        status=Status.SUCCEEDED,
        summary=summary[:400],
        result_count=result_count,
        finished_at=timezone.now(),
    )


def enqueue(
    *, kind: str, title: str, func: Callable[[], tuple[str, int]]
) -> BackgroundTask:
    """Registra e executa ``func``, que devolve (resumo, quantidade)."""
    from entries.tasks import run_background

    ai = active_ai()
    task = BackgroundTask.objects.create(
        kind=kind, title=title[:400], provider=ai["provider"], model=ai["model"]
    )
    stale = BackgroundTask.objects.values_list("pk", flat=True)[TASK_HISTORY:]
    BackgroundTask.objects.filter(pk__in=list(stale)).delete()

    if task_mode() == AppSettings.TaskMode.EAGER:
        _run_task(task.pk, func)
    else:
        run_background(_run_task, task.pk, func)
    task.refresh_from_db()
    return task


def expire_lost_tasks() -> None:
    """Marca como falhas as tarefas interrompidas por reinício do servidor."""
    Status = BackgroundTask.Status
    BackgroundTask.objects.filter(
        status__in=[Status.QUEUED, Status.RUNNING],
        created_at__lt=timezone.now() - TASK_TIMEOUT,
    ).update(
        status=Status.FAILED,
        error="Tarefa interrompida antes de terminar. Tente novamente.",
        finished_at=timezone.now(),
    )


def task_message(request: HttpRequest, task: BackgroundTask, queued: str) -> None:
    if task.status == BackgroundTask.Status.FAILED:
        messages.error(request, task.error)
    elif task.status == BackgroundTask.Status.SUCCEEDED:
        messages.success(request, task.summary)
    else:
        messages.info(request, queued)


# -- Tela -----------------------------------------------------------------------
def _secret_status(secret: str) -> dict[str, Any]:
    masked = f"••••{secret[-4:]}" if len(secret) > 12 else ""
    return {"configured": bool(secret), "masked": masked}


def settings_snapshot() -> dict[str, Any]:
    """Estado exibido na tela; credenciais aparecem apenas mascaradas."""
    config = AppSettings.load()
    ai = active_ai(config)
    last_test = None
    if config.telegram_tested_at:
        last_test = {
            "ok": config.telegram_test_ok,
            "message": config.telegram_test_message,
            "tested_at": config.telegram_tested_at,
        }
    return {
        "ai_provider": ai["provider"],
        "ai_model": ai["model"],
        "providers": [
            {"id": name, "label": PROVIDER_LABELS[name]} for name in PROVIDERS
        ],
        "provider_models": {
            name: [{"id": item, "label": item} for item in provider_models(name)]
            for name in PROVIDERS
        },
        "secrets": {name: _secret_status(_provider_secret(name)) for name in PROVIDERS},
        "telegram": {
            "enabled": config.telegram_enabled,
            "secret": _secret_status(telegram_token()),
            "allowed_user_ids_text": ", ".join(telegram_allowed_ids(config)),
            "last_test": last_test,
        },
        "task_mode": task_mode(config),
    }

