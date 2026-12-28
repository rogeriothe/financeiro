from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import BinaryIO

import fitz
from django.db import transaction as db_transaction
from django.db.models import QuerySet
from django.utils import timezone

from configuracoes.services import build_active_provider
from core.ai import AIAttachment, AIError
from core.models import Category
from entries.models import CostCenter

from .models import CENT, Cartao, Gasto

logger = logging.getLogger(__name__)

DEFAULT_FALLBACK_LABEL = "-- definir depois --"
# "LOJA X 03/10", "LOJA X PARC 03/10", "LOJA X - Parcela 3 de 10".
INSTALLMENT_SUFFIX = re.compile(
    r"[\s\-–(]*(parc(ela)?\.?\s*)?\d{1,2}\s*(/|de)\s*\d{1,2}\)?\s*$",
    re.IGNORECASE,
)


def clean_description(value: str) -> str:
    """Tira o número da parcela do fim da descrição."""
    text = " ".join(value.split())
    cleaned = INSTALLMENT_SUFFIX.sub("", text).strip(" -–")
    return cleaned or text


def description_key(value: str) -> str:
    """Forma comparável da descrição: sem acento, caixa, espaços ou parcela."""
    text = unicodedata.normalize("NFKD", clean_description(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^0-9a-z]+", "", text.casefold())


class InvoiceImportError(Exception):
    pass


@dataclass(frozen=True)
class ExtractedTransaction:
    """Uma linha da fatura. ``valor_total`` é o da compra inteira."""

    data_compra: datetime
    descricao: str
    valor_total: Decimal
    categoria: str
    centro_custo: str
    parcela_atual: int
    total_parcelas: int
    observacao: str

    @property
    def valor_parcela(self) -> Decimal:
        return _installment(self.valor_total, self.total_parcelas)


def _installment(total: Decimal, parcelas: int) -> Decimal:
    # Mesmo arredondamento de Gasto.valor_parcela.
    return (total / max(parcelas, 1)).quantize(CENT, rounding=ROUND_HALF_UP)


def gasto_signature(
    *, data_compra: datetime, descricao: str, total_parcelas: int, valor_parcela
) -> tuple:
    """Identifica a mesma compra em faturas diferentes, qualquer que seja a parcela."""
    return (
        timezone.localtime(data_compra).date(),
        description_key(descricao),
        total_parcelas,
        Decimal(valor_parcela).quantize(CENT),
    )


@dataclass(frozen=True)
class InvoiceImportResult:
    imported_count: int
    ignored_count: int
    created_ids: list[int]


class InvoiceExtractor:
    """Extrai lançamentos de uma fatura em PDF usando o provedor de IA configurado."""

    def __init__(self, provider=None):
        self.provider = provider or build_active_provider()

    @property
    def provider_label(self) -> str:
        return self.provider.provider_label

    @property
    def model_name(self) -> str:
        return self.provider.model_name

    def extract_transactions(
        self,
        *,
        pdf_bytes: bytes,
        categories: list[str],
        cost_centers: list[str],
        current_year: int,
    ) -> list[ExtractedTransaction]:
        prompt = self._build_prompt(
            categories=categories,
            cost_centers=cost_centers,
            current_year=current_year,
        )
        attachment = AIAttachment(
            data=pdf_bytes,
            mime_type="application/pdf",
            filename="fatura.pdf",
        )
        try:
            payload = self.provider.generate_json(prompt=prompt, attachments=[attachment])
        except AIError as exc:
            raise InvoiceImportError(str(exc)) from exc
        if isinstance(payload, dict):
            payload = [payload]
        return [self._normalize_item(item, current_year=current_year) for item in payload]

    def _build_prompt(
        self,
        *,
        categories: list[str],
        cost_centers: list[str],
        current_year: int,
    ) -> str:
        return f"""
Analise esta fatura de cartão de crédito e extraia os lançamentos de compra em JSON.

Regras:
- Responda apenas JSON válido, sem markdown.
- Retorne uma lista de objetos.
- Cada objeto deve conter exatamente:
  - "date": string no formato YYYY-MM-DD
  - "description": texto da compra
  - "value": número decimal positivo com o valor cobrado nesta fatura (o da parcela, quando parcelado)
  - "category": categoria em português
  - "cost_center": centro de custo em português
  - "installment_current": número inteiro da parcela atual
  - "installment_total": número inteiro do total de parcelas
  - "observation": texto curto opcional (ex.: cidade, cotação de compra internacional); vazio se não houver
- Se a fatura não informar o ano da compra, infira pelo contexto da própria fatura; se ainda assim não for possível, use {current_year}.
- Se a compra for à vista, use 1 e 1 para as parcelas.
- Em compras parceladas, "date" é a data da compra original mostrada na fatura, e "description" não inclui o número da parcela (ex.: "LOJA X 03/10" vira "LOJA X", parcela 3 de 10).
- Copie a descrição como aparece na fatura, sem resumir nem traduzir.
- Compras iguais repetidas na fatura (mesma data, descrição e valor) são linhas separadas: retorne cada uma.
- Use estas categorias quando houver correspondência clara: {json.dumps(categories, ensure_ascii=False)}.
- Use estes centros de custo quando houver correspondência clara: {json.dumps(cost_centers, ensure_ascii=False)}.
- Se não localizar categoria ou centro de custo com segurança, retorne exatamente "{DEFAULT_FALLBACK_LABEL}".
- Ignore totais, pagamentos, encargos globais e resumos; extraia somente as linhas de compra/transação.
"""

    def _normalize_item(
        self,
        item: dict[str, object],
        *,
        current_year: int,
    ) -> ExtractedTransaction:
        raw_date = str(item.get("date", "")).strip()
        if not raw_date:
            raise InvoiceImportError(
                f"Um lançamento retornado pelo {self.provider_label} veio sem data."
            )
        parsed_date = date.fromisoformat(raw_date)
        if parsed_date.year < 1900:
            parsed_date = parsed_date.replace(year=current_year)
        aware_datetime = timezone.make_aware(datetime.combine(parsed_date, time.min))
        installment_value = Decimal(str(item.get("value", "0"))).copy_abs()
        parcela_atual = max(int(item.get("installment_current", 1) or 1), 1)
        total_parcelas = max(int(item.get("installment_total", 1) or 1), 1)
        if parcela_atual > total_parcelas:
            parcela_atual = total_parcelas
        return ExtractedTransaction(
            data_compra=aware_datetime,
            descricao=clean_description(str(item.get("description", ""))),
            # A fatura mostra a parcela; o gasto guarda a compra inteira, e as
            # parcelas seguintes saem projetadas nas próximas faturas.
            valor_total=(installment_value * total_parcelas).quantize(CENT),
            categoria=str(item.get("category", DEFAULT_FALLBACK_LABEL)).strip()
            or DEFAULT_FALLBACK_LABEL,
            centro_custo=str(item.get("cost_center", DEFAULT_FALLBACK_LABEL)).strip()
            or DEFAULT_FALLBACK_LABEL,
            parcela_atual=parcela_atual,
            total_parcelas=total_parcelas,
            observacao=str(item.get("observation", "")).strip(),
        )


def build_extractor() -> InvoiceExtractor:
    """Mantido por compatibilidade: monta o extrator com o provedor configurado."""
    return InvoiceExtractor()


class InvoiceImportService:
    def __init__(self, extractor: InvoiceExtractor | None = None):
        self.extractor = extractor or build_extractor()

    def import_pdf(self, *, cartao: Cartao, uploaded_file: BinaryIO, filename: str) -> InvoiceImportResult:
        pdf_bytes = self._prepare_pdf(uploaded_file)
        transactions = self.extractor.extract_transactions(
            pdf_bytes=pdf_bytes,
            categories=list(
                Category.objects.order_by("description").values_list(
                    "description",
                    flat=True,
                )
            ),
            cost_centers=list(
                CostCenter.objects.order_by("description").values_list(
                    "description",
                    flat=True,
                )
            ),
            current_year=timezone.localdate().year,
        )
        with db_transaction.atomic():
            return self._save_transactions(
                cartao=cartao, transactions=transactions, filename=filename
            )

    def _save_transactions(
        self,
        *,
        cartao: Cartao,
        transactions: list[ExtractedTransaction],
        filename: str,
    ) -> InvoiceImportResult:
        """Grava só o que ainda não existe, para reimportar sem duplicar.

        A mesma compra é reconhecida em qualquer fatura (a parcela 4/10 do mês
        seguinte casa com o gasto criado pela 3/10), e compras idênticas
        repetidas contam uma a uma.
        """
        existing = self._existing_by_signature(cartao, transactions)
        fallback_category = self._ensure_category(DEFAULT_FALLBACK_LABEL)
        fallback_cost_center = self._ensure_cost_center(DEFAULT_FALLBACK_LABEL)
        imported_count = 0
        ignored_count = 0
        created_ids: list[int] = []
        for transaction in transactions:
            if not transaction.descricao or transaction.valor_total <= 0:
                ignored_count += 1
                continue
            signature = gasto_signature(
                data_compra=transaction.data_compra,
                descricao=transaction.descricao,
                total_parcelas=transaction.total_parcelas,
                valor_parcela=transaction.valor_parcela,
            )
            matches = existing[signature]
            if matches:
                gasto = matches.pop(0)
                # Fatura mais antiga importada depois: projeta desde esta parcela.
                if transaction.parcela_atual < gasto.parcela_atual:
                    gasto.parcela_atual = transaction.parcela_atual
                    gasto.save(update_fields=["parcela_atual", "updated_at"])
                ignored_count += 1
                continue
            category = self._resolve_by_description(
                queryset=Category.objects.all(),
                description=transaction.categoria,
            ) or fallback_category
            cost_center = self._resolve_by_description(
                queryset=CostCenter.objects.all(),
                description=transaction.centro_custo,
            ) or fallback_cost_center
            observacao = transaction.observacao or f"Importado da fatura PDF: {filename}"
            gasto = Gasto.objects.create(
                cartao=cartao,
                categoria=category,
                cost_center=cost_center,
                data_compra=transaction.data_compra,
                descricao=transaction.descricao,
                valor_total=transaction.valor_total,
                parcela_atual=transaction.parcela_atual,
                total_parcelas=transaction.total_parcelas,
                observacao=observacao,
            )
            created_ids.append(gasto.pk)
            imported_count += 1
        return InvoiceImportResult(
            imported_count=imported_count,
            ignored_count=ignored_count,
            created_ids=created_ids,
        )

    def _existing_by_signature(
        self, cartao: Cartao, transactions: list[ExtractedTransaction]
    ) -> dict[tuple, list[Gasto]]:
        dates = {timezone.localtime(t.data_compra).date() for t in transactions}
        existing: dict[tuple, list[Gasto]] = defaultdict(list)
        gastos = (
            Gasto.objects.select_for_update()
            .filter(cartao=cartao, data_compra__date__in=dates)
            .order_by("pk")
        )
        for gasto in gastos:
            signature = gasto_signature(
                data_compra=gasto.data_compra,
                descricao=gasto.descricao,
                total_parcelas=gasto.total_parcelas,
                valor_parcela=gasto.valor_parcela,
            )
            existing[signature].append(gasto)
        return existing

    def _prepare_pdf(self, uploaded_file: BinaryIO) -> bytes:
        pdf_bytes = uploaded_file.read()
        if not pdf_bytes:
            raise InvoiceImportError("O PDF enviado está vazio.")
        try:
            document = fitz.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:  # pragma: no cover - library-specific errors
            raise InvoiceImportError("Não foi possível abrir o PDF enviado.") from exc
        return document.tobytes()

    def _resolve_by_description(
        self,
        *,
        queryset: QuerySet,
        description: str,
    ):
        if not description:
            return None
        return queryset.filter(description__iexact=description.strip()).first()

    def _ensure_category(self, description: str) -> Category:
        category, _ = Category.objects.get_or_create(description=description)
        return category

    def _ensure_cost_center(self, description: str) -> CostCenter:
        cost_center, _ = CostCenter.objects.get_or_create(description=description)
        return cost_center
