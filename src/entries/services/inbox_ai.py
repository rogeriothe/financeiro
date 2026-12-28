"""Análise de comprovantes da Inbox usando o provedor de IA configurado.

A IA apenas sugere. Ela nunca cria Entry, nunca cria categorias/centros de custo e
nunca altera registros financeiros existentes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.utils import timezone

from configuracoes.anonimizacao import (
    anonimizar_pdf,
    anonimizar_texto,
    termos_cadastrados,
)
from configuracoes.services import build_active_provider
from core import defaults
from core.ai import AIAttachment, AIError
from core.models import Category
from entries.models import CostCenter, Entry, InboxItem
from entries.services.inbox import (
    parse_iso_date,
    parse_money,
    suggest_from_history,
)

logger = logging.getLogger(__name__)

PAYMENT_METHOD_VALUES = [choice.value for choice in Entry.PaymentMethod]
TRANSACTION_TYPE_VALUES = [choice.value for choice in InboxItem.TransactionType]
ATTACHMENT_ROLE_VALUES = [
    InboxItem.AttachmentRole.FATURA.value,
    InboxItem.AttachmentRole.COMPROVANTE.value,
]

RESULT_SCHEMA_NAME = "comprovante_financeiro"


def build_result_schema(
    *,
    category_ids: list[int],
    cost_center_ids: list[int],
) -> dict[str, Any]:
    """JSON Schema compartilhado entre os provedores (structured output)."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "transaction_type": {
                "type": ["string", "null"],
                "enum": [*TRANSACTION_TYPE_VALUES, None],
            },
            "description": {"type": ["string", "null"]},
            "amount": {"type": ["number", "null"]},
            "transaction_date": {
                "type": ["string", "null"],
                "description": "Data efetiva da transação no formato YYYY-MM-DD.",
            },
            "payment_method": {
                "type": ["string", "null"],
                "enum": [*PAYMENT_METHOD_VALUES, None],
            },
            "recipient_name": {"type": ["string", "null"]},
            "category_id": {
                "type": ["integer", "null"],
                "enum": [*category_ids, None],
            },
            "cost_center_id": {
                "type": ["integer", "null"],
                "enum": [*cost_center_ids, None],
            },
            "confidence": {"type": ["number", "null"]},
            "attachment_roles": {
                "type": "array",
                "description": (
                    "Classificação de cada anexo enviado, identificado pelo índice "
                    "(0, 1, ...): 'fatura' para boleto/fatura/conta/nota fiscal, "
                    "'comprovante' para recibo/comprovante de pagamento, ou null."
                ),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "index": {"type": "integer"},
                        "role": {
                            "type": ["string", "null"],
                            "enum": [*ATTACHMENT_ROLE_VALUES, None],
                        },
                    },
                    "required": ["index", "role"],
                },
            },
        },
        "required": [
            "transaction_type",
            "description",
            "amount",
            "transaction_date",
            "payment_method",
            "recipient_name",
            "category_id",
            "cost_center_id",
            "confidence",
            "attachment_roles",
        ],
    }


def build_prompt(
    *,
    categories: list[Category],
    cost_centers: list[CostCenter],
    today: str,
    original_text: str = "",
    attachment_descriptions: list[str] | None = None,
) -> str:
    category_lines = "\n".join(
        f"  - {category.pk}: {category.description}" for category in categories
    ) or "  (nenhuma cadastrada)"
    cost_center_lines = "\n".join(
        f"  - {center.pk}: {center.description}" for center in cost_centers
    ) or "  (nenhum cadastrado)"
    attachments_block = ""
    if attachment_descriptions:
        attachment_lines = "\n".join(
            f"  - Anexo {idx}: {desc}"
            for idx, desc in enumerate(attachment_descriptions)
        )
        attachments_block = (
            "\nAnexos enviados (na ordem em que aparecem):\n"
            f"{attachment_lines}\n"
        )
    multi_doc_rule = (
        "- Todos os anexos e textos enviados pertencem à MESMA transação financeira "
        "(por exemplo: boleto/fatura/nota fiscal + comprovante de pagamento, ou texto "
        "do boleto + PDF). Combine as evidências de todos eles para extrair a melhor "
        "descrição, destinatário, valor, data e forma de pagamento.\n"
        if len(attachment_descriptions or []) > 1
        or (attachment_descriptions and original_text.strip())
        else ""
    )
    extra_text = (
        f"\nTexto enviado junto com o comprovante:\n{original_text.strip()}\n"
        if original_text.strip()
        else ""
    )
    return f"""
Você analisa comprovantes financeiros (PIX, transferências, boletos, recibos, notas).
Extraia apenas fatos presentes no documento. Hoje é {today}.

Regras obrigatórias:
{multi_doc_rule}- Nunca invente informação: use null sempre que não houver evidência clara.
- "transaction_type": "expense" quando o dinheiro saiu do titular, "income" quando entrou.
- "amount": valor efetivamente transacionado, sempre positivo, em número decimal.
- "transaction_date": data em que o pagamento/recebimento ocorreu (YYYY-MM-DD).
  Ignore datas secundárias como vencimento, emissão ou validade do documento.
- "payment_method": use um destes valores apenas com evidência explícita: {PAYMENT_METHOD_VALUES}.
- "recipient_name": nome do destinatário/estabelecimento; "description": resumo curto da transação.
- "category_id" e "cost_center_id": escolha SOMENTE um dos IDs listados abaixo ou null.
  Nunca invente IDs e nunca proponha criar categorias novas.
- "confidence": número entre 0 e 1 indicando sua confiança geral na extração.
- "attachment_roles": para cada anexo listado (por índice 0, 1, ...), informe "role" como
  "fatura" (boleto, fatura, conta ou nota fiscal), "comprovante" (recibo ou comprovante
  de pagamento/transferência) ou null quando não estiver claro. Se não houver anexos,
  retorne lista vazia [].
- Responda apenas com o JSON pedido, sem markdown e sem explicações.

Categorias disponíveis:
{category_lines}

Centros de custo disponíveis:
{cost_center_lines}
{attachments_block}{extra_text}""".strip()


@dataclass
class AIExtraction:
    transaction_type: str = ""
    description: str = ""
    amount: Decimal | None = None
    transaction_date: Any = None
    payment_method: str = ""
    recipient_name: str = ""
    category_id: int | None = None
    cost_center_id: int | None = None
    confidence: Decimal | None = None
    attachment_roles: dict[int, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


def _sanitize(
    payload: Any,
    *,
    valid_category_ids: set[int],
    valid_cost_center_ids: set[int],
    attachment_count: int = 0,
) -> AIExtraction:
    """Valida a resposta da IA no backend (IDs, enums, valores, datas)."""
    if isinstance(payload, list):
        payload = payload[0] if payload else {}
    if not isinstance(payload, dict):
        raise AIError("Resposta da IA em formato inesperado.")

    transaction_type = str(payload.get("transaction_type") or "").strip().lower()
    if transaction_type not in TRANSACTION_TYPE_VALUES:
        transaction_type = ""

    payment_method = str(payload.get("payment_method") or "").strip()
    if payment_method not in PAYMENT_METHOD_VALUES:
        payment_method = ""

    category_id = payload.get("category_id")
    category_id = category_id if category_id in valid_category_ids else None
    cost_center_id = payload.get("cost_center_id")
    cost_center_id = cost_center_id if cost_center_id in valid_cost_center_ids else None

    confidence = payload.get("confidence")
    try:
        confidence_value = (
            None if confidence is None else Decimal(str(confidence)).quantize(Decimal("0.001"))
        )
    except (ArithmeticError, ValueError):
        confidence_value = None
    if confidence_value is not None:
        confidence_value = max(Decimal("0"), min(Decimal("1"), confidence_value))

    attachment_roles: dict[int, str] = {}
    raw_roles = payload.get("attachment_roles")
    if isinstance(raw_roles, list) and attachment_count > 0:
        for entry in raw_roles:
            if not isinstance(entry, dict):
                continue
            index = entry.get("index")
            role = str(entry.get("role") or "").strip().lower()
            if (
                isinstance(index, int)
                and not isinstance(index, bool)
                and 0 <= index < attachment_count
                and role in ATTACHMENT_ROLE_VALUES
            ):
                attachment_roles[index] = role

    return AIExtraction(
        transaction_type=transaction_type,
        description=str(payload.get("description") or "").strip()[:255],
        amount=parse_money(payload.get("amount")),
        transaction_date=parse_iso_date(payload.get("transaction_date")),
        payment_method=payment_method,
        recipient_name=str(payload.get("recipient_name") or "").strip()[:255],
        category_id=category_id,
        cost_center_id=cost_center_id,
        confidence=confidence_value,
        attachment_roles=attachment_roles,
        raw=payload,
    )


def analyze_inbox_item(item: InboxItem, *, provider=None) -> AIExtraction:
    """Chama o provedor de IA e devolve a extração já validada."""
    categories = list(Category.objects.order_by("description"))
    cost_centers = list(CostCenter.objects.order_by("description"))
    provider = provider or build_active_provider()

    # O comprovante guardado é o original; a IA recebe a cópia sem os dados
    # pessoais cadastrados (imagens seguem como estão).
    termos = termos_cadastrados()
    slots = item.get_attachments()
    attachments: list[AIAttachment] = []
    attachment_descriptions: list[str] = []
    for slot in slots:
        slot.file.open("rb")
        try:
            data = slot.file.read()
        finally:
            slot.file.close()
        mime_type = slot.mime_type or "application/pdf"
        filename = anonimizar_texto(slot.filename or "comprovante", termos)
        if mime_type == "application/pdf":
            data = anonimizar_pdf(data, termos)
        attachments.append(
            AIAttachment(
                data=data,
                mime_type=mime_type,
                filename=filename,
            )
        )
        attachment_descriptions.append(f"{filename} ({mime_type})")
    if not attachments and not item.original_text.strip():
        raise AIError("Item sem comprovante ou texto para analisar.")

    prompt = build_prompt(
        categories=categories,
        cost_centers=cost_centers,
        today=timezone.localdate().isoformat(),
        original_text=anonimizar_texto(item.original_text, termos),
        attachment_descriptions=attachment_descriptions,
    )
    schema = build_result_schema(
        category_ids=[category.pk for category in categories],
        cost_center_ids=[center.pk for center in cost_centers],
    )
    payload = provider.generate_json(
        prompt=prompt,
        attachments=attachments,
        schema=schema,
        schema_name=RESULT_SCHEMA_NAME,
    )
    return _sanitize(
        payload,
        valid_category_ids={category.pk for category in categories},
        valid_cost_center_ids={center.pk for center in cost_centers},
        attachment_count=len(slots),
    )


def process_inbox_item(item_id: int, *, force: bool = False, provider=None) -> InboxItem | None:
    """Processa um item da Inbox com IA. Erros nunca removem o item da Inbox."""
    item = (
        InboxItem.objects.prefetch_related("extra_attachments")
        .filter(pk=item_id)
        .first()
    )
    if item is None:
        logger.warning("Inbox: item %s não encontrado para análise.", item_id)
        return None
    if item.is_imported or item.is_merged:
        return item
    if item.is_manually_edited and not force:
        logger.info(
            "Inbox: item %s foi editado manualmente; análise da IA ignorada.", item.pk
        )
        return item

    item.ai_status = InboxItem.AIStatus.PROCESSING
    item.save(update_fields=["ai_status", "updated_at"])

    provider = provider or _safe_build_provider(item)
    if provider is None:
        return item

    try:
        extraction = analyze_inbox_item(item, provider=provider)
    except AIError as exc:
        return _register_error(item, provider=provider, message=str(exc))
    except Exception as exc:  # noqa: BLE001 - qualquer falha mantém o item na Inbox
        logger.exception("Inbox: falha inesperada ao analisar item %s.", item.pk)
        return _register_error(item, provider=provider, message=str(exc))

    _apply_extraction(item, extraction, provider=provider)
    logger.info(
        "Inbox: item %s analisado por %s (confiança=%s).",
        item.pk,
        provider.provider_name,
        extraction.confidence,
    )
    return item


def _safe_build_provider(item: InboxItem):
    try:
        return build_active_provider()
    except AIError as exc:
        _register_error(item, provider=None, message=str(exc))
        return None


def _register_error(item: InboxItem, *, provider, message: str) -> InboxItem:
    item.ai_status = InboxItem.AIStatus.ERROR
    item.ai_error = message[:2000]
    item.ai_processed_at = timezone.now()
    if provider is not None:
        item.ai_provider = provider.provider_name
        item.ai_model = provider.model_name
    # O ciclo de vida do item continua pendente: revisão manual segue possível.
    item.status = item.status or InboxItem.Status.PENDING
    item.save(
        update_fields=[
            "ai_status",
            "ai_error",
            "ai_processed_at",
            "ai_provider",
            "ai_model",
            "status",
            "updated_at",
        ]
    )
    logger.warning("Inbox: erro da IA no item %s: %s", item.pk, message)
    return item


def _apply_extraction(item: InboxItem, extraction: AIExtraction, *, provider) -> None:
    item.description = extraction.description or item.description
    item.recipient_name = extraction.recipient_name or item.recipient_name
    if extraction.amount is not None:
        item.amount = extraction.amount
    if extraction.transaction_date is not None:
        item.transaction_date = extraction.transaction_date
    item.transaction_type = extraction.transaction_type or item.transaction_type
    item.payment_method = extraction.payment_method or item.payment_method
    fallback_category = defaults.fallback_category()
    fallback_cost_center = defaults.fallback_cost_center()
    # "-- definir depois --" conta como não localizado: a IA e o histórico
    # ainda podem classificar.
    if item.category_id == fallback_category.pk:
        item.category_id = None
    if item.cost_center_id == fallback_cost_center.pk:
        item.cost_center_id = None
    item.category_id = extraction.category_id or item.category_id
    item.cost_center_id = extraction.cost_center_id or item.cost_center_id

    # Histórico local complementa o que a IA não classificou (nunca sobrescreve).
    if item.category_id is None or item.cost_center_id is None:
        suggestion = suggest_from_history(
            recipient_name=item.recipient_name,
            description=item.description,
        )
        if suggestion.has_data:
            item.category_id = item.category_id or suggestion.category_id
            item.cost_center_id = item.cost_center_id or suggestion.cost_center_id

    item.category_id = item.category_id or fallback_category.pk
    item.cost_center_id = item.cost_center_id or fallback_cost_center.pk

    if extraction.attachment_roles:
        slots = item.get_attachments()
        for index, role in extraction.attachment_roles.items():
            if index >= len(slots):
                continue
            slot = slots[index]
            if slot.key == "primary":
                item.attachment_role = role
            elif slot.extra_attachment is not None:
                slot.extra_attachment.role = role
                slot.extra_attachment.save(update_fields=["role"])

    item.ai_provider = provider.provider_name
    item.ai_model = provider.model_name
    item.ai_confidence = extraction.confidence
    item.ai_raw_result = extraction.raw
    item.ai_error = ""
    item.ai_status = InboxItem.AIStatus.PROCESSED
    item.ai_processed_at = timezone.now()
    item.save()
