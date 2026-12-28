from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.ai import PROVIDERS

from .forms import DadoPessoalForm
from .models import AppSettings, BackgroundTask, DadoPessoal
from .services import (
    PROVIDER_LABELS,
    check_telegram_connection,
    expire_lost_tasks,
    parse_telegram_ids,
    provider_models,
    settings_snapshot,
    task_mode,
    telegram_token,
)


def _task_payload(task: BackgroundTask) -> dict[str, Any]:
    return {
        "id": task.pk,
        "kind": task.kind,
        "title": task.title,
        "status": task.status,
        "summary": task.summary,
        "error": task.error,
        "result_count": task.result_count,
    }


@login_required
@require_GET
def index(request: HttpRequest) -> HttpResponse:
    expire_lost_tasks()
    config = settings_snapshot()
    return render(
        request,
        "configuracoes/index.html",
        {
            "config": config,
            "active_models": config["provider_models"].get(config["ai_provider"], []),
            "recent_tasks": BackgroundTask.objects.all()[:15],
            "dados_pessoais": DadoPessoal.objects.all(),
        },
    )


@login_required
@require_POST
def save_ai(request: HttpRequest) -> HttpResponse:
    provider = request.POST.get("ai_provider", "")
    if provider not in PROVIDERS:
        messages.error(request, "Selecione um provedor de IA válido.")
        return redirect("configuracoes:index")
    models = provider_models(provider)
    model = request.POST.get("ai_model", "")
    config = AppSettings.load()
    config.ai_provider = provider
    config.ai_model = model if model in models else models[0]
    config.save()
    messages.success(
        request,
        f"Configurações de IA salvas ({PROVIDER_LABELS[provider]} · "
        f"{config.ai_model}).",
    )
    return redirect("configuracoes:index")


@login_required
@require_POST
def save_telegram(request: HttpRequest) -> HttpResponse:
    ids, invalid = parse_telegram_ids(request.POST.get("telegram_allowed_user_ids", ""))
    if invalid:
        messages.error(
            request,
            f"Nada foi salvo: IDs inválidos ({', '.join(invalid[:3])}). Informe "
            "apenas IDs numéricos do Telegram separados por vírgula.",
        )
        return redirect("configuracoes:index")
    config = AppSettings.load()
    config.telegram_enabled = "telegram_enabled" in request.POST
    config.telegram_allowed_user_ids = ", ".join(ids)
    config.save()
    messages.success(request, "Configurações do Telegram salvas com sucesso.")
    return redirect("configuracoes:index")


@login_required
@require_POST
def run_telegram_test(request: HttpRequest) -> HttpResponse:
    ok, message = check_telegram_connection(telegram_token())
    config = AppSettings.load()
    config.telegram_test_ok = ok
    config.telegram_test_message = message[:255]
    config.telegram_tested_at = timezone.now()
    config.save()
    messages.add_message(request, messages.SUCCESS if ok else messages.ERROR, message)
    return redirect("configuracoes:index")


@login_required
@require_POST
def save_task_mode(request: HttpRequest) -> HttpResponse:
    eager = request.POST.get("task_mode") == AppSettings.TaskMode.EAGER
    config = AppSettings.load()
    config.task_mode = (
        AppSettings.TaskMode.EAGER if eager else AppSettings.TaskMode.ASYNC
    )
    config.save()
    messages.success(
        request,
        "Fila configurada para execução imediata (síncrona)."
        if eager
        else "Fila configurada para execução em segundo plano.",
    )
    return redirect("configuracoes:index")


@login_required
@require_GET
def task_list(request: HttpRequest) -> JsonResponse:
    expire_lost_tasks()
    tasks = [_task_payload(task) for task in BackgroundTask.objects.all()[:20]]
    return JsonResponse({"mode": task_mode(), "tasks": tasks})


@login_required
@require_GET
def task_detail(request: HttpRequest, pk: int) -> JsonResponse:
    expire_lost_tasks()
    return JsonResponse(_task_payload(get_object_or_404(BackgroundTask, pk=pk)))


def _form_error(request: HttpRequest, form: DadoPessoalForm) -> None:
    erros = [erro for lista in form.errors.values() for erro in lista]
    messages.error(request, " ".join(erros) or "Revise o dado pessoal.")


@login_required
@require_POST
def dado_pessoal_create(request: HttpRequest) -> HttpResponse:
    form = DadoPessoalForm(request.POST)
    if form.is_valid():
        dado = form.save()
        messages.success(request, f"Dado pessoal '{dado.descricao}' cadastrado.")
    else:
        _form_error(request, form)
    return redirect(f"{reverse('configuracoes:index')}#dados-pessoais")


@login_required
@require_POST
def dado_pessoal_update(request: HttpRequest, pk: int) -> HttpResponse:
    dado = get_object_or_404(DadoPessoal, pk=pk)
    form = DadoPessoalForm(request.POST, instance=dado)
    if form.is_valid():
        form.save()
        messages.success(request, f"Dado pessoal '{dado.descricao}' atualizado.")
    else:
        _form_error(request, form)
    return redirect(f"{reverse('configuracoes:index')}#dados-pessoais")


@login_required
@require_POST
def dado_pessoal_delete(request: HttpRequest, pk: int) -> HttpResponse:
    dado = get_object_or_404(DadoPessoal, pk=pk)
    dado.delete()
    messages.success(request, f"Dado pessoal '{dado.descricao}' removido.")
    return redirect(f"{reverse('configuracoes:index')}#dados-pessoais")
