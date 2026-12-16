"""Regras de negócio da Inbox (camada entre captura e lançamento definitivo).

A Inbox é genérica: Telegram, upload web, e-mail, CSV ou API chamam
``create_inbox_item`` informando apenas a origem e os dados que possuem.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.core.files.base import ContentFile, File
from django.db import models, transaction
from django.utils import timezone

from entries.forms import EntryForm, InboxLinkEntryForm
from entries.models import Entry, InboxItem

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
    item.status = InboxItem.Status.DISCARDED
    item.save(update_fields=["status", "updated_at"])
    logger.info("Inbox: item %s descartado.", item.pk)
    return item


def restore_inbox_item(item: InboxItem) -> InboxItem:
    if item.is_imported:
        return item
    item.status = InboxItem.Status.PENDING
    item.save(update_fields=["status", "updated_at"])
    return item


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
        "category": item.category_id,
        "cost_center": item.cost_center_id,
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


def import_inbox_item(item: InboxItem, *, form: EntryForm) -> Entry:
    """Cria o Entry a partir do formulário revisado. Idempotente e transacional."""
    with transaction.atomic():
        locked = InboxItem.objects.select_for_update().get(pk=item.pk)
        if locked.is_imported:
            logger.warning("Inbox: tentativa de reimportar item %s.", locked.pk)
            raise InboxAlreadyImportedError(
                "Este item da Inbox já gerou um lançamento."
            )
        if not form.is_valid():
            raise InboxValidationError(form)

        entry = form.save(commit=False)
        if not entry.comprovante and locked.attachment:
            entry.comprovante = _copy_attachment(locked)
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


def _copy_attachment(item: InboxItem) -> ContentFile:
    """Copia o arquivo da Inbox para o comprovante do Entry.

    A cópia mantém os dois registros independentes: apagar o item da Inbox nunca
    remove o comprovante do lançamento.
    """
    item.attachment.open("rb")
    try:
        content = item.attachment.read()
    finally:
        item.attachment.close()
    filename = item.original_filename or item.attachment.name.rsplit("/", 1)[-1]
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

    category_id = _most_common(entry.category_id for entry in entries)
    cost_center_id = _most_common(entry.cost_center_id for entry in entries)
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


def link_inbox_item_to_entry(item: InboxItem, *, form: InboxLinkEntryForm) -> Entry:
    """Liquida um lançamento em aberto com os dados do item. Idempotente."""
    with transaction.atomic():
        locked = InboxItem.objects.select_for_update().get(pk=item.pk)
        if locked.is_imported:
            logger.warning("Inbox: tentativa de revincular item %s.", locked.pk)
            raise InboxAlreadyImportedError(
                "Este item da Inbox já gerou um lançamento."
            )
        if not form.is_valid():
            raise InboxValidationError(form)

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
        if not entry.comprovante and locked.attachment:
            entry.comprovante = _copy_attachment(locked)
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
