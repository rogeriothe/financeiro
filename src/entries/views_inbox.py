"""Telas web da Inbox: lista, revisão, importação, descarte e reprocessamento."""

from __future__ import annotations

import logging
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import EntryForm, InboxItemForm
from .models import InboxItem
from .services.inbox import (
    InboxAlreadyImportedError,
    InboxValidationError,
    discard_inbox_item,
    entry_initial_from_item,
    find_similar_entries,
    import_inbox_item,
    mark_manually_edited,
)
from .services.inbox_ai import process_inbox_item

logger = logging.getLogger(__name__)

STATUS_FILTERS = {
    "pending": {"status": InboxItem.Status.PENDING},
    "imported": {"status": InboxItem.Status.IMPORTED},
    "discarded": {"status": InboxItem.Status.DISCARDED},
    "ai_error": {"ai_status": InboxItem.AIStatus.ERROR},
    "all": {},
}
DEFAULT_FILTER = "pending"

FILTER_LABELS = [
    ("pending", "Pendentes"),
    ("imported", "Importados"),
    ("discarded", "Descartados"),
    ("ai_error", "Com erro de IA"),
    ("all", "Todos"),
]


def _base_queryset():
    return InboxItem.objects.select_related("category", "cost_center", "imported_entry")


@login_required
@require_GET
def inbox_list(request: HttpRequest) -> HttpResponse:
    selected = request.GET.get("filter", DEFAULT_FILTER)
    if selected not in STATUS_FILTERS:
        selected = DEFAULT_FILTER
    items = _base_queryset().filter(**STATUS_FILTERS[selected])[:100]
    return render(
        request,
        "entries/inbox/list.html",
        {
            "items": items,
            "selected_filter": selected,
            "filters": FILTER_LABELS,
        },
    )


def _detail_context(
    item: InboxItem,
    *,
    form: EntryForm | None = None,
    suggestion_form: InboxItemForm | None = None,
) -> dict[str, Any]:
    if form is None:
        form = EntryForm(initial=entry_initial_from_item(item))
    return {
        "item": item,
        "form": form,
        "suggestion_form": suggestion_form or InboxItemForm(instance=item),
        "similar_entries": find_similar_entries(item),
    }


@login_required
@require_http_methods(["GET"])
def inbox_detail(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(_base_queryset(), pk=pk)
    return render(request, "entries/inbox/detail.html", _detail_context(item))


@login_required
@require_POST
def inbox_import(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(_base_queryset(), pk=pk)
    form = EntryForm(request.POST, request.FILES)
    try:
        entry = import_inbox_item(item, form=form)
    except InboxAlreadyImportedError as exc:
        messages.warning(request, str(exc))
        return redirect("entries:inbox_detail", pk=item.pk)
    except InboxValidationError as exc:
        messages.error(request, str(exc))
        return render(
            request,
            "entries/inbox/detail.html",
            _detail_context(item, form=exc.form),
            status=400,
        )

    messages.success(
        request,
        f"Lançamento '{entry.description}' criado a partir da Inbox.",
    )
    return redirect("entries:inbox_list")


@login_required
@require_POST
def inbox_discard(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(InboxItem, pk=pk)
    try:
        discard_inbox_item(item)
    except InboxAlreadyImportedError as exc:
        messages.warning(request, str(exc))
        return redirect("entries:inbox_detail", pk=item.pk)
    messages.success(request, "Item descartado. O comprovante foi preservado.")
    return redirect("entries:inbox_list")


@login_required
@require_POST
def inbox_reprocess(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(InboxItem, pk=pk)
    if item.is_imported:
        messages.warning(request, "Item já importado não é reprocessado.")
        return redirect("entries:inbox_detail", pk=item.pk)
    if item.is_manually_edited:
        messages.warning(
            request,
            "Este item já foi editado manualmente; a IA não sobrescreve suas alterações.",
        )
        return redirect("entries:inbox_detail", pk=item.pk)

    process_inbox_item(item.pk)
    item.refresh_from_db()
    if item.ai_status == InboxItem.AIStatus.ERROR:
        messages.error(request, f"A IA falhou: {item.ai_error}")
    else:
        messages.success(request, "Análise da IA atualizada.")
    return redirect("entries:inbox_detail", pk=item.pk)


@login_required
@require_POST
def inbox_save_draft(request: HttpRequest, pk: int) -> HttpResponse:
    """Salva correções manuais nas sugestões, sem criar o lançamento."""
    item = get_object_or_404(_base_queryset(), pk=pk)
    if item.is_imported:
        messages.warning(request, "Item já importado não pode ser alterado.")
        return redirect("entries:inbox_detail", pk=item.pk)

    suggestion_form = InboxItemForm(request.POST, instance=item)
    if not suggestion_form.is_valid():
        messages.error(request, "Corrija os erros das sugestões antes de salvar.")
        return render(
            request,
            "entries/inbox/detail.html",
            _detail_context(item, suggestion_form=suggestion_form),
            status=400,
        )
    item = suggestion_form.save()
    mark_manually_edited(item)
    messages.success(request, "Sugestões atualizadas. A IA não sobrescreverá suas edições.")
    return redirect("entries:inbox_detail", pk=item.pk)
