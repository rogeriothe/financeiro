"""Regras de negócio da Inbox (camada entre captura e lançamento definitivo).

A Inbox é genérica: Telegram, upload web, e-mail, CSV ou API chamam
``create_inbox_item`` informando apenas a origem e os dados que possuem.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.core.files.base import ContentFile, File
from django.db import models, transaction
from django.utils import timezone

from core import defaults
from entries.forms import EntryForm, InboxLinkEntryForm
from entries.models import Entry, InboxAttachment, InboxAttachmentSlot, InboxItem

logger = logging.getLogger(__name__)

SIMILAR_ENTRY_DAYS = 3
SIMILAR_ENTRY_LIMIT = 5
HISTORY_MIN_OCCURRENCES = 2
HISTORY_LOOKUP_LIMIT = 50

SUGGESTION_FIELDS = (
    "description",
    "amount",
    "transaction_date",
    "transaction_type",
    "payment_method",
    "recipient_name",
    "category",
    "cost_center",
)

MIME_BY_EXTENSION = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}


class InboxError(Exception):
    """Erro de negócio da Inbox."""


class InboxAlreadyImportedError(InboxError):
    """O item já gerou um lançamento."""


class InboxAlreadyMergedError(InboxError):
    """O item já foi mesclado em outro rascunho."""


class InboxMergeError(InboxError):
    """Não foi possível juntar os rascunhos selecionados."""


class InboxEntryAlreadyLinkedError(InboxError):
    """O lançamento escolhido já está vinculado a outro item da Inbox."""


class InboxValidationError(InboxError):
    """Os dados enviados não passaram na validação do formulário."""

    def __init__(self, form: forms.Form):
        super().__init__("Corrija os erros antes de importar o lançamento.")
        self.form = form


@dataclass(frozen=True)
class HistorySuggestion:
    category_id: int | None = None
    cost_center_id: int | None = None
    matched_description: str = ""

    @property
    def has_data(self) -> bool:
        return bool(self.category_id or self.cost_center_id)


def guess_mime_type(filename: str, fallback: str = "") -> str:
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return MIME_BY_EXTENSION.get(extension, fallback)


def parse_money(raw_value: Any) -> Decimal | None:
    """Converte 'R$ 1.234,56', '1,234.56' ou '1234.56' em Decimal absoluto."""
    if raw_value in (None, ""):
        return None
    if isinstance(raw_value, Decimal):
        return raw_value.copy_abs()
    if isinstance(raw_value, (int, float)):
        return Decimal(str(raw_value)).copy_abs()

    text = re.sub(r"[^\d,.-]", "", str(raw_value)).strip()
    if not text:
        return None
    if "," in text and "." in text:
        # O último separador é o decimal.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text).copy_abs()
    except (InvalidOperation, ValueError):
        return None


def parse_iso_date(raw_value: Any) -> date | None:
    if not raw_value:
        return None
    if isinstance(raw_value, date):
        return raw_value
    try:
        return date.fromisoformat(str(raw_value).strip()[:10])
    except ValueError:
        return None


@transaction.atomic
def create_inbox_item(
    *,
    source: str = InboxItem.Source.TELEGRAM,
    attachment: File | None = None,
    attachment_name: str = "",
    original_filename: str = "",
    mime_type: str = "",
    original_text: str = "",
    received_at=None,
    external_id: str = "",
    telegram_user_id: int | None = None,
    telegram_chat_id: int | None = None,
    telegram_message_id: int | None = None,
    **suggested_fields: Any,
) -> tuple[InboxItem, bool]:
    """Cria (ou recupera) um item da Inbox. Devolve ``(item, created)``.

    A criação nunca depende da IA: o comprovante é preservado primeiro.
    """
    existing = _find_existing(
        telegram_chat_id=telegram_chat_id,
        telegram_message_id=telegram_message_id,
        external_id=external_id,
        source=source,
    )
    if existing is not None:
        logger.info("Inbox: mensagem duplicada ignorada (item %s).", existing.pk)
        return existing, False

    item = InboxItem(
        source=source,
        original_filename=original_filename or attachment_name,
        mime_type=mime_type or guess_mime_type(original_filename or attachment_name),
        original_text=original_text or "",
        external_id=external_id or "",
        telegram_user_id=telegram_user_id,
        telegram_chat_id=telegram_chat_id,
        telegram_message_id=telegram_message_id,
        received_at=received_at or timezone.now(),
        **{key: value for key, value in suggested_fields.items() if value is not None},
    )
    if attachment is not None:
        item.attachment.save(
            attachment_name or original_filename or "comprovante",
            attachment,
            save=False,
        )
    item.save()
    logger.info(
        "Inbox: item %s criado (origem=%s, arquivo=%s).",
        item.pk,
        item.source,
        item.original_filename or "-",
    )
    return item, True


def _find_existing(
    *,
    telegram_chat_id: int | None,
    telegram_message_id: int | None,
    external_id: str,
    source: str,
) -> InboxItem | None:
    if telegram_chat_id is not None and telegram_message_id is not None:
        return InboxItem.objects.filter(
            telegram_chat_id=telegram_chat_id,
            telegram_message_id=telegram_message_id,
        ).first()
    if external_id:
        return InboxItem.objects.filter(source=source, external_id=external_id).first()
    return None


def mark_manually_edited(item: InboxItem) -> None:
    item.manually_edited_at = timezone.now()
    item.save(update_fields=["manually_edited_at", "updated_at"])


def discard_inbox_item(item: InboxItem) -> InboxItem:
    """Descarta o item (soft-state). O comprovante é preservado."""
    if item.is_imported:
        raise InboxAlreadyImportedError(
            "Item já importado não pode ser descartado."
        )
    if item.is_merged:
        raise InboxAlreadyMergedError(
            "Item já mesclado em outro rascunho não pode ser descartado."
        )
    item.status = InboxItem.Status.DISCARDED
    item.save(update_fields=["status", "updated_at"])
    logger.info("Inbox: item %s descartado.", item.pk)
    return item


def restore_inbox_item(item: InboxItem) -> InboxItem:
    if item.is_imported or item.is_merged:
        return item
    item.status = InboxItem.Status.PENDING
    item.save(update_fields=["status", "updated_at"])
    return item


def _combine_texts(texts: Iterable[str]) -> str:
    parts: list[str] = []
    for raw in texts:
        cleaned = (raw or "").strip()
        if cleaned and cleaned not in parts:
            parts.append(cleaned)
    return "\n\n".join(parts)


def merge_candidates_for_item(item: InboxItem) -> models.QuerySet[InboxItem]:
    """Outros rascunhos pendentes que podem ser juntados com ``item``."""
    return (
        InboxItem.objects.filter(status=InboxItem.Status.PENDING)
        .exclude(pk=item.pk)
        .prefetch_related("extra_attachments")
        .order_by("-received_at", "-pk")[:50]
    )


def merge_inbox_items(
    item_ids: Sequence[int],
    *,
    primary_id: int | None = None,
) -> InboxItem:
    """Junta 2+ rascunhos pendentes em um único InboxItem para nova análise por IA."""
    unique_ids: list[int] = list(dict.fromkeys(int(pk) for pk in item_ids))
    if primary_id is not None:
        primary_pk = int(primary_id)
        if primary_pk not in unique_ids:
            unique_ids.insert(0, primary_pk)
    else:
        primary_pk = None

    if len(unique_ids) < 2:
        raise InboxMergeError("Selecione pelo menos dois rascunhos para juntar.")

    with transaction.atomic():
        locked_items = list(
            InboxItem.objects.select_for_update()
            .filter(pk__in=unique_ids)
            .order_by("pk")
        )
        by_id = {item.pk: item for item in locked_items}
        if len(by_id) != len(unique_ids):
            raise InboxMergeError("Um ou mais rascunhos selecionados não existem.")

        for item in locked_items:
            if not item.is_pending:
                raise InboxMergeError(
                    f"O item #{item.pk} não está pendente e não pode ser juntado."
                )

        ordered = sorted(locked_items, key=lambda item: (item.received_at, item.pk))
        primary = by_id[primary_pk] if primary_pk is not None else ordered[0]
        secondaries = [item for item in ordered if item.pk != primary.pk]

        primary.attachment_role = InboxItem.AttachmentRole.UNKNOWN
        primary.extra_attachments.update(role=InboxItem.AttachmentRole.UNKNOWN)

        for secondary in secondaries:
            for slot in secondary.get_attachments():
                copied = _copy_slot(slot)
                mime_type = slot.mime_type or guess_mime_type(slot.filename)
                if not primary.attachment:
                    primary.attachment.save(slot.filename, copied, save=False)
                    primary.original_filename = slot.filename
                    primary.mime_type = mime_type
                    primary.attachment_role = InboxItem.AttachmentRole.UNKNOWN
                else:
                    extra = InboxAttachment(
                        inbox_item=primary,
                        original_filename=slot.filename,
                        mime_type=mime_type,
                        role=InboxItem.AttachmentRole.UNKNOWN,
                        source_inbox_item=secondary,
                    )
                    extra.file.save(slot.filename, copied, save=False)
                    extra.save()

        primary.original_text = _combine_texts(
            [primary.original_text, *(item.original_text for item in secondaries)]
        )
        primary.description = ""
        primary.recipient_name = ""
        primary.amount = None
        primary.transaction_date = None
        primary.transaction_type = ""
        primary.payment_method = ""
        primary.category = None
        primary.cost_center = None
        primary.manually_edited_at = None
        primary.ai_status = InboxItem.AIStatus.PENDING
        primary.ai_error = ""
        primary.ai_confidence = None
        primary.ai_raw_result = None
        primary.ai_processed_at = None
        primary.save()

        for secondary in secondaries:
            secondary.status = InboxItem.Status.MERGED
            secondary.merged_into = primary
            secondary.save(update_fields=["status", "merged_into", "updated_at"])

    primary.refresh_from_db()
    logger.info(
        "Inbox: itens %s mesclados no item %s.",
        [item.pk for item in secondaries],
        primary.pk,
    )
    return primary


def default_entry_attachment_slots(item: InboxItem) -> tuple[str, str]:
    """Sugere os slots ``(fatura_key, comprovante_key)`` a partir dos papéis da IA."""
    slots = item.get_attachments()
    if not slots:
        return "", ""

    fatura_key = ""
    comprovante_key = ""
    for slot in slots:
        if slot.role == InboxItem.AttachmentRole.FATURA and not fatura_key:
            fatura_key = slot.key
        elif slot.role == InboxItem.AttachmentRole.COMPROVANTE and not comprovante_key:
            comprovante_key = slot.key

    remaining = [
        slot.key
        for slot in slots
        if slot.key not in {fatura_key, comprovante_key}
    ]
    if not comprovante_key and remaining:
        comprovante_key = remaining.pop(0)
    if not fatura_key and remaining:
        fatura_key = remaining.pop(0)
    return fatura_key, comprovante_key


def _resolve_entry_slots(
    item: InboxItem,
    *,
    fatura_slot: str | None,
    comprovante_slot: str | None,
) -> tuple[InboxAttachmentSlot | None, InboxAttachmentSlot | None]:
    slots_by_key = {slot.key: slot for slot in item.get_attachments()}
    if fatura_slot is None and comprovante_slot is None:
        fatura_key, comprovante_key = default_entry_attachment_slots(item)
    else:
        fatura_key = (fatura_slot or "").strip()
        comprovante_key = (comprovante_slot or "").strip()

    if fatura_key and fatura_key == comprovante_key:
        raise InboxError("Escolha arquivos diferentes para Fatura e Comprovante.")
    if fatura_key and fatura_key not in slots_by_key:
        raise InboxError("O anexo selecionado para Fatura não pertence a este item.")
    if comprovante_key and comprovante_key not in slots_by_key:
        raise InboxError(
            "O anexo selecionado para Comprovante não pertence a este item."
        )
    return slots_by_key.get(fatura_key), slots_by_key.get(comprovante_key)


def entry_initial_from_item(item: InboxItem) -> dict[str, Any]:
    """Dados iniciais do EntryForm a partir das sugestões da Inbox."""
    transaction_date = item.transaction_date or timezone.localdate()
    tipo = (
        EntryForm.RECEIVE
        if item.transaction_type == InboxItem.TransactionType.INCOME
        else EntryForm.PAY
    )
    amount = abs(item.amount) if item.amount is not None else None
    initial: dict[str, Any] = {
        "description": item.description or item.recipient_name or "",
        "category": item.category_id or defaults.fallback_category().pk,
        "cost_center": item.cost_center_id or defaults.fallback_cost_center().pk,
        "forma_pagamento": item.payment_method or Entry.PaymentMethod.PIX,
        "due_date": transaction_date,
        "tipo_lancamento": tipo,
        "original_value": amount,
    }
    # Comprovante indica transação já efetivada: sugerimos liquidada na mesma data.
    if amount is not None:
        initial["payment_date"] = transaction_date
        initial["received_value"] = amount
    return initial


def import_inbox_item(
    item: InboxItem,
    *,
    form: EntryForm,
    fatura_slot: str | None = None,
    comprovante_slot: str | None = None,
) -> Entry:
    """Cria o Entry a partir do formulário revisado. Idempotente e transacional."""
    with transaction.atomic():
        locked = InboxItem.objects.select_for_update().get(pk=item.pk)
        if locked.is_imported:
            logger.warning("Inbox: tentativa de reimportar item %s.", locked.pk)
            raise InboxAlreadyImportedError(
                "Este item da Inbox já gerou um lançamento."
            )
        if locked.is_merged:
            raise InboxAlreadyMergedError(
                "Este item foi mesclado em outro rascunho e não pode ser importado."
            )
        if not form.is_valid():
            raise InboxValidationError(form)

        try:
            fatura_obj, comprovante_obj = _resolve_entry_slots(
                locked,
                fatura_slot=fatura_slot,
                comprovante_slot=comprovante_slot,
            )
        except InboxError as exc:
            form.add_error(None, str(exc))
            raise InboxValidationError(form) from exc

        entry = form.save(commit=False)
        if not entry.fatura and fatura_obj is not None:
            entry.fatura = _copy_slot(fatura_obj)
        if not entry.comprovante and comprovante_obj is not None:
            entry.comprovante = _copy_slot(comprovante_obj)
        entry.save()
        form.save_m2m()

        locked.status = InboxItem.Status.IMPORTED
        locked.imported_entry = entry
        locked.imported_at = timezone.now()
        locked.save(
            update_fields=["status", "imported_entry", "imported_at", "updated_at"]
        )

    item.refresh_from_db()
    logger.info("Inbox: item %s importado como lançamento %s.", item.pk, entry.pk)
    return entry


def _copy_slot(slot: InboxAttachmentSlot) -> ContentFile:
    """Copia um anexo da Inbox para um arquivo independente no Entry ou InboxAttachment.

    A cópia mantém os registros independentes: apagar um item da Inbox nunca
    remove arquivos já copiados para o lançamento ou outro rascunho.
    """
    slot.file.open("rb")
    try:
        content = slot.file.read()
    finally:
        slot.file.close()
    filename = slot.filename or slot.file.name.rsplit("/", 1)[-1]
    return ContentFile(content, name=filename)


def find_similar_entries(item: InboxItem) -> list[Entry]:
    """Heurística de possível duplicidade — apenas informativa, nunca bloqueia."""
    if item.amount is None:
        return []
    amount = abs(item.amount)
    queryset = Entry.objects.filter(original_value__in=[amount, -amount])
    reference_date = item.transaction_date
    if reference_date:
        queryset = queryset.filter(
            due_date__range=(
                reference_date - timedelta(days=SIMILAR_ENTRY_DAYS),
                reference_date + timedelta(days=SIMILAR_ENTRY_DAYS),
            )
        )
    if item.imported_entry_id:
        queryset = queryset.exclude(pk=item.imported_entry_id)
    return list(
        queryset.select_related("category", "cost_center").order_by("-due_date")[
            :SIMILAR_ENTRY_LIMIT
        ]
    )


def _history_terms(*values: str) -> list[str]:
    terms: list[str] = []
    for value in values:
        for token in re.split(r"[^0-9A-Za-zÀ-ÿ]+", value or ""):
            token = token.strip()
            if len(token) >= 4:
                terms.append(token)
    return terms[:3]


def suggest_from_history(
    *,
    recipient_name: str = "",
    description: str = "",
) -> HistorySuggestion:
    """Sugere categoria/centro de custo a partir de lançamentos anteriores parecidos.

    Busca textual simples (sem embeddings): suficiente para o MVP e determinística,
    por isso roda antes da IA.
    """
    terms = _history_terms(recipient_name, description)
    if not terms:
        return HistorySuggestion()

    queryset = Entry.objects.none()
    for term in terms:
        queryset = queryset | Entry.objects.filter(description__icontains=term)
    entries = list(
        queryset.order_by("-created_at")[:HISTORY_LOOKUP_LIMIT]
    )
    if len(entries) < HISTORY_MIN_OCCURRENCES:
        return HistorySuggestion()

    # "-- definir depois --" não é classificação: não serve de sugestão.
    fallback_category_id = defaults.fallback_category().pk
    fallback_cost_center_id = defaults.fallback_cost_center().pk
    category_id = _most_common(
        entry.category_id
        for entry in entries
        if entry.category_id != fallback_category_id
    )
    cost_center_id = _most_common(
        entry.cost_center_id
        for entry in entries
        if entry.cost_center_id != fallback_cost_center_id
    )
    return HistorySuggestion(
        category_id=category_id,
        cost_center_id=cost_center_id,
        matched_description=entries[0].description,
    )


def _most_common(values: Iterable[int | None]) -> int | None:
    counts: dict[int, int] = {}
    for value in values:
        if value is None:
            continue
        counts[value] = counts.get(value, 0) + 1
    if not counts:
        return None
    best_id, best_count = max(counts.items(), key=lambda pair: pair[1])
    return best_id if best_count >= HISTORY_MIN_OCCURRENCES else None


def open_entries_for_link() -> models.QuerySet[Entry]:
    """Lançamentos em aberto ainda não vinculados a nenhum item da Inbox."""
    return (
        Entry.objects.open()
        .filter(inbox_item__isnull=True)
        .select_related("category", "cost_center")
        .order_by("-due_date", "-created_at")
    )


def suggest_entry_for_item(item: InboxItem) -> Entry | None:
    """Melhor candidato para vínculo: mesmo valor com sinal e vencimento próximo."""
    signed = item.signed_amount
    if signed is None:
        return None
    queryset = open_entries_for_link().filter(original_value=signed)
    if item.transaction_date:
        queryset = queryset.filter(
            due_date__range=(
                item.transaction_date - timedelta(days=SIMILAR_ENTRY_DAYS),
                item.transaction_date + timedelta(days=SIMILAR_ENTRY_DAYS),
            )
        )
    return queryset.first()


def link_initial_from_item(item: InboxItem) -> dict[str, Any]:
    """Dados iniciais do formulário de vínculo a partir das sugestões da Inbox."""
    suggestion = suggest_entry_for_item(item)
    initial: dict[str, Any] = {
        "entry": suggestion.pk if suggestion else None,
        "payment_date": item.transaction_date or timezone.localdate(),
    }
    if item.amount is not None:
        initial["received_value"] = abs(item.amount)
    elif suggestion is not None:
        initial["received_value"] = abs(suggestion.original_value)
    return initial


def link_inbox_item_to_entry(
    item: InboxItem,
    *,
    form: InboxLinkEntryForm,
    fatura_slot: str | None = None,
    comprovante_slot: str | None = None,
) -> Entry:
    """Liquida um lançamento em aberto com os dados do item. Idempotente."""
    with transaction.atomic():
        locked = InboxItem.objects.select_for_update().get(pk=item.pk)
        if locked.is_imported:
            logger.warning("Inbox: tentativa de revincular item %s.", locked.pk)
            raise InboxAlreadyImportedError(
                "Este item da Inbox já gerou um lançamento."
            )
        if locked.is_merged:
            raise InboxAlreadyMergedError(
                "Este item foi mesclado em outro rascunho e não pode ser vinculado."
            )
        if not form.is_valid():
            raise InboxValidationError(form)

        try:
            fatura_obj, comprovante_obj = _resolve_entry_slots(
                locked,
                fatura_slot=fatura_slot,
                comprovante_slot=comprovante_slot,
            )
        except InboxError as exc:
            form.add_error(None, str(exc))
            raise InboxValidationError(form) from exc

        entry = Entry.objects.select_for_update().get(
            pk=form.cleaned_data["entry"].pk
        )
        if InboxItem.objects.filter(imported_entry=entry).exists():
            raise InboxEntryAlreadyLinkedError(
                "Este lançamento já está vinculado a outro item da Inbox."
            )

        multiplier = -1 if entry.original_value < 0 else 1
        entry.received_value = form.cleaned_data["received_value"] * multiplier
        entry.payment_date = form.cleaned_data["payment_date"]
        updated_fields = ["received_value", "payment_date", "updated_at"]
        if not entry.fatura and fatura_obj is not None:
            entry.fatura = _copy_slot(fatura_obj)
            updated_fields.append("fatura")
        if not entry.comprovante and comprovante_obj is not None:
            entry.comprovante = _copy_slot(comprovante_obj)
            updated_fields.append("comprovante")
        entry.save(update_fields=updated_fields)

        locked.status = InboxItem.Status.IMPORTED
        locked.imported_entry = entry
        locked.imported_at = timezone.now()
        locked.save(
            update_fields=["status", "imported_entry", "imported_at", "updated_at"]
        )

    item.refresh_from_db()
    logger.info(
        "Inbox: item %s vinculado ao lançamento existente %s.", item.pk, entry.pk
    )
    return entry
