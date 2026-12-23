"""Telas web da Inbox: lista, revisão, importação (novo lançamento ou vínculo
com um lançamento em aberto), descarte e reprocessamento."""

from __future__ import annotations

import logging
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from configuracoes.models import BackgroundTask
from configuracoes.services import enqueue, task_message
from core.ai import AIError
from core.models import Category
from core.web import form_values

from .forms import EntryForm, InboxItemForm, InboxLinkEntryForm
from .models import CostCenter, Entry, InboxItem
from .services.inbox import (
    InboxAlreadyImportedError,
    InboxAlreadyMergedError,
    InboxEntryAlreadyLinkedError,
    InboxMergeError,
    InboxValidationError,
    default_entry_attachment_slots,
    discard_inbox_item,
    entry_initial_from_item,
    find_similar_entries,
    import_inbox_item,
    link_inbox_item_to_entry,
    link_initial_from_item,
    mark_manually_edited,
    merge_candidates_for_item,
    merge_inbox_items,
    open_entries_for_link,
)
from .services.inbox_ai import process_inbox_item

logger = logging.getLogger(__name__)

STATUS_FILTERS = {
    "pending": Q(status=InboxItem.Status.PENDING),
    "imported": Q(status=InboxItem.Status.IMPORTED),
    "discarded": Q(status=InboxItem.Status.DISCARDED),
    "ai_error": Q(ai_status=InboxItem.AIStatus.ERROR)
    & ~Q(status=InboxItem.Status.MERGED),
    "all": Q(),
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
    return InboxItem.objects.select_related(
        "category", "cost_center", "imported_entry", "merged_into"
    ).prefetch_related("extra_attachments", "merged_sources")


def _extract_attachment_slots(request: HttpRequest) -> tuple[str | None, str | None]:
    if (
        "inbox_fatura_slot" not in request.POST
        and "inbox_comprovante_slot" not in request.POST
    ):
        return None, None
    return (
        request.POST.get("inbox_fatura_slot", ""),
        request.POST.get("inbox_comprovante_slot", ""),
    )


def _enqueue_ai_analysis(
    request: HttpRequest,
    item: InboxItem,
    *,
    force: bool = False,
    queued_message: str = "Análise da IA em segundo plano.",
) -> None:
    def run() -> tuple[str, int]:
        processed = process_inbox_item(item.pk, force=force)
        if processed is None:
            raise AIError("O item não existe mais.")
        if processed.ai_status == InboxItem.AIStatus.ERROR:
            raise AIError(processed.ai_error)
        return "Análise da IA atualizada.", 1

    label = item.description or item.original_filename or "texto"
    task = enqueue(
        kind=BackgroundTask.Kind.INBOX_AI,
        title=f"Inbox #{item.pk} · {label}",
        func=run,
    )
    task_message(request, task, queued_message)


@login_required
@require_GET
def inbox_list(request: HttpRequest) -> HttpResponse:
    selected = request.GET.get("filter", DEFAULT_FILTER)
    if selected not in STATUS_FILTERS:
        selected = DEFAULT_FILTER
    lookup = STATUS_FILTERS[selected]
    queryset = _base_queryset().filter(lookup) if lookup else _base_queryset()
    items = list(queryset[:100])
    counts = InboxItem.objects.aggregate(
        **{
            name: Count("pk", filter=cond) if cond else Count("pk")
            for name, cond in STATUS_FILTERS.items()
        }
    )
    has_mergeable = sum(1 for item in items if item.is_pending) >= 2
    return render(
        request,
        "entries/inbox/list.html",
        {
            "items": items,
            "selected_filter": selected,
            "has_mergeable": has_mergeable,
            "filters": [
                {"value": value, "label": label, "count": counts[value]}
                for value, label in FILTER_LABELS
            ],
        },
    )


def _detail_context(
    item: InboxItem,
    *,
    form: EntryForm | None = None,
    suggestion_form: InboxItemForm | None = None,
    link_form: InboxLinkEntryForm | None = None,
    selected_fatura_slot: str | None = None,
    selected_comprovante_slot: str | None = None,
) -> dict[str, Any]:
    if form is None:
        form = EntryForm(initial=entry_initial_from_item(item))
    open_entries = open_entries_for_link()
    if link_form is None:
        link_form = InboxLinkEntryForm(
            queryset=open_entries,
            initial=link_initial_from_item(item),
        )
    # A aba de vínculo abre por padrão quando há um candidato provável.
    link_is_default = link_form.is_bound or bool(link_form.initial.get("entry"))
    suggestion_form = suggestion_form or InboxItemForm(instance=item)
    attachments = item.get_attachments()
    default_fatura_slot, default_comprovante_slot = default_entry_attachment_slots(item)
    if selected_fatura_slot is None:
        selected_fatura_slot = default_fatura_slot
    if selected_comprovante_slot is None:
        selected_comprovante_slot = default_comprovante_slot
    merge_candidates = list(merge_candidates_for_item(item)) if item.is_pending else []
    merged_sources = list(item.merged_sources.all())
    return {
        "item": item,
        "attachments": attachments,
        "selected_fatura_slot": selected_fatura_slot,
        "selected_comprovante_slot": selected_comprovante_slot,
        "merge_candidates": merge_candidates,
        "merged_sources": merged_sources,
        "form": form,
        "form_values": form_values(form),
        "form_errors": form.errors,
        "suggestion_form": suggestion_form,
        "suggestion_values": form_values(suggestion_form),
        "link_form": link_form,
        "link_values": form_values(link_form),
        "link_errors": link_form.errors,
        "open_entries": open_entries,
        "categories": Category.objects.order_by("description"),
        "cost_centers": CostCenter.objects.order_by("description"),
        "payment_methods": Entry.PaymentMethod.values,
        "has_open_entries": open_entries.exists(),
        "link_is_default": link_is_default,
        "similar_entries": find_similar_entries(item),
    }


@login_required
@require_http_methods(["GET"])
def inbox_detail(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(_base_queryset(), pk=pk)
    return render(request, "entries/inbox/detail.html", _detail_context(item))


@login_required
@require_POST
def inbox_merge(request: HttpRequest) -> HttpResponse:
    """Junta 2+ rascunhos pendentes e enfileira nova análise por IA."""
    primary_raw = (request.POST.get("primary_id") or "").strip()
    primary_id: int | None = None
    if primary_raw:
        try:
            primary_id = int(primary_raw)
        except ValueError:
            messages.warning(request, "Item principal inválido para junção.")
            return redirect("entries:inbox_list")

    item_ids: list[int] = []
    for raw_id in request.POST.getlist("item_ids"):
        raw_id = raw_id.strip()
        if not raw_id:
            continue
        try:
            item_ids.append(int(raw_id))
        except ValueError:
            messages.warning(request, "Seleção inválida de rascunhos para junção.")
            if primary_id is not None:
                return redirect("entries:inbox_detail", pk=primary_id)
            return redirect("entries:inbox_list")

    try:
        primary = merge_inbox_items(item_ids, primary_id=primary_id)
    except InboxMergeError as exc:
        messages.warning(request, str(exc))
        if primary_id is not None:
            return redirect("entries:inbox_detail", pk=primary_id)
        return redirect("entries:inbox_list")

    _enqueue_ai_analysis(
        request,
        primary,
        force=True,
        queued_message="Rascunhos juntados. Análise da IA em segundo plano.",
    )
    return redirect("entries:inbox_detail", pk=primary.pk)


@login_required
@require_POST
def inbox_import(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(_base_queryset(), pk=pk)
    form = EntryForm(request.POST, request.FILES)
    fatura_slot, comprovante_slot = _extract_attachment_slots(request)
    try:
        entry = import_inbox_item(
            item,
            form=form,
            fatura_slot=fatura_slot,
            comprovante_slot=comprovante_slot,
        )
    except (InboxAlreadyImportedError, InboxAlreadyMergedError) as exc:
        messages.warning(request, str(exc))
        return redirect("entries:inbox_detail", pk=item.pk)
    except InboxValidationError as exc:
        messages.error(request, str(exc))
        return render(
            request,
            "entries/inbox/detail.html",
            _detail_context(
                item,
                form=exc.form,
                selected_fatura_slot=fatura_slot,
                selected_comprovante_slot=comprovante_slot,
            ),
            status=400,
        )

    messages.success(
        request,
        f"Lançamento '{entry.description}' criado a partir da Inbox.",
    )
    return redirect("entries:inbox_list")


@login_required
@require_POST
def inbox_link(request: HttpRequest, pk: int) -> HttpResponse:
    """Vincula o item a um lançamento em aberto já existente, liquidando-o."""
    item = get_object_or_404(_base_queryset(), pk=pk)
    form = InboxLinkEntryForm(request.POST, queryset=open_entries_for_link())
    fatura_slot, comprovante_slot = _extract_attachment_slots(request)
    try:
        entry = link_inbox_item_to_entry(
            item,
            form=form,
            fatura_slot=fatura_slot,
            comprovante_slot=comprovante_slot,
        )
    except (
        InboxAlreadyImportedError,
        InboxAlreadyMergedError,
        InboxEntryAlreadyLinkedError,
    ) as exc:
        messages.warning(request, str(exc))
        return redirect("entries:inbox_detail", pk=item.pk)
    except InboxValidationError as exc:
        messages.error(request, str(exc))
        return render(
            request,
            "entries/inbox/detail.html",
            _detail_context(
                item,
                link_form=exc.form,
                selected_fatura_slot=fatura_slot,
                selected_comprovante_slot=comprovante_slot,
            ),
            status=400,
        )

    messages.success(
        request,
        f"Lançamento '{entry.description}' liquidado com o comprovante da Inbox.",
    )
    return redirect("entries:inbox_list")


@login_required
@require_POST
def inbox_discard(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(InboxItem, pk=pk)
    try:
        discard_inbox_item(item)
    except (InboxAlreadyImportedError, InboxAlreadyMergedError) as exc:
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
    if item.is_merged:
        messages.warning(request, "Item já mesclado em outro rascunho não é reprocessado.")
        return redirect("entries:inbox_detail", pk=item.pk)
    if item.is_manually_edited:
        messages.warning(
            request,
            "Este item já foi editado manualmente; a IA não sobrescreve suas alterações.",
        )
        return redirect("entries:inbox_detail", pk=item.pk)

    _enqueue_ai_analysis(request, item)
    return redirect("entries:inbox_detail", pk=item.pk)


@login_required
@require_POST
def inbox_save_draft(request: HttpRequest, pk: int) -> HttpResponse:
    """Salva correções manuais nas sugestões, sem criar o lançamento."""
    item = get_object_or_404(_base_queryset(), pk=pk)
    if item.is_imported:
        messages.warning(request, "Item já importado não pode ser alterado.")
        return redirect("entries:inbox_detail", pk=item.pk)
    if item.is_merged:
        messages.warning(request, "Item já mesclado não pode ser alterado.")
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
