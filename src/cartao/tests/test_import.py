from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from cartao.models import Cartao, Gasto
from cartao.services import (
    DEFAULT_FALLBACK_LABEL,
    ExtractedTransaction,
    InvoiceImportService,
)
from core.models import Category
from entries.models import CostCenter


class _FakeExtractor:
    def __init__(self, transactions: list[ExtractedTransaction]):
        self.transactions = transactions

    def extract_transactions(self, **kwargs):
        return self.transactions


class InvoiceImportServiceTests(TestCase):
    def setUp(self) -> None:
        self.cartao = Cartao.objects.create(
            nome_apelido="Nubank",
            dia_fechamento=15,
            dia_vencimento=22,
            limite_total=Decimal("3000.00"),
        )

    def test_import_creates_gasto_with_fallback_category_and_cost_center(self) -> None:
        transaction = ExtractedTransaction(
            data_compra=timezone.make_aware(datetime(2026, 2, 10, 0, 0)),
            descricao="Mercado Central",
            valor_total=Decimal("120.00"),
            categoria="Categoria inexistente",
            centro_custo="Centro inexistente",
            parcela_atual=1,
            total_parcelas=1,
            observacao="Importado pelo teste",
        )
        service = InvoiceImportService(extractor=_FakeExtractor([transaction]))
        service._prepare_pdf = lambda uploaded_file: b"fake-pdf"  # type: ignore[method-assign]

        result = service.import_pdf(
            cartao=self.cartao,
            uploaded_file=SimpleUploadedFile("fatura.pdf", b"fake"),
            filename="fatura.pdf",
        )

        self.assertEqual(result.imported_count, 1)
        gasto = Gasto.objects.get(pk=result.created_ids[0])
        self.assertEqual(gasto.categoria.description, DEFAULT_FALLBACK_LABEL)
        self.assertEqual(gasto.cost_center.description, DEFAULT_FALLBACK_LABEL)
        self.assertEqual(gasto.observacao, "Importado pelo teste")

    def test_import_ignores_duplicate_gasto(self) -> None:
        categoria = Category.objects.create(description="Alimentação")
        centro = CostCenter.objects.create(description="Casa")
        data_compra = timezone.make_aware(datetime(2026, 2, 10, 0, 0))
        Gasto.objects.create(
            cartao=self.cartao,
            categoria=categoria,
            cost_center=centro,
            data_compra=data_compra,
            descricao="Mercado Central",
            valor_total=Decimal("120.00"),
            parcela_atual=1,
            total_parcelas=1,
        )
        transaction = ExtractedTransaction(
            data_compra=data_compra,
            descricao="Mercado Central",
            valor_total=Decimal("120.00"),
            categoria="Alimentação",
            centro_custo="Casa",
            parcela_atual=1,
            total_parcelas=1,
            observacao="",
        )
        service = InvoiceImportService(extractor=_FakeExtractor([transaction]))
        service._prepare_pdf = lambda uploaded_file: b"fake-pdf"  # type: ignore[method-assign]

        result = service.import_pdf(
            cartao=self.cartao,
            uploaded_file=SimpleUploadedFile("fatura.pdf", b"fake"),
            filename="fatura.pdf",
        )

        self.assertEqual(result.imported_count, 0)
        self.assertEqual(result.ignored_count, 1)
        self.assertEqual(Gasto.objects.count(), 1)


class _FakeProvider:
    provider_label = "Fake"
    model_name = "fake"

    def __init__(self, payload):
        self.payload = payload

    def generate_json(self, **kwargs):
        return self.payload


class InvoiceIdempotencyTests(TestCase):
    def setUp(self) -> None:
        self.cartao = Cartao.objects.create(
            nome_apelido="Visa",
            dia_fechamento=5,
            dia_vencimento=12,
            limite_total=Decimal("10000.00"),
        )

    def _line(self, description, value, current=1, total=1, day="2026-11-20"):
        return {
            "date": day,
            "description": description,
            "value": value,
            "category": "",
            "cost_center": "",
            "installment_current": current,
            "installment_total": total,
            "observation": "",
        }

    def _import(self, lines):
        from cartao.services import InvoiceExtractor

        service = InvoiceImportService(
            extractor=InvoiceExtractor(provider=_FakeProvider(lines))
        )
        service._prepare_pdf = lambda uploaded_file: b"fake-pdf"  # type: ignore[method-assign]
        return service.import_pdf(
            cartao=self.cartao,
            uploaded_file=SimpleUploadedFile("fatura.pdf", b"fake"),
            filename="fatura.pdf",
        )

    def test_installment_value_becomes_purchase_total_and_projects_future(self):
        self._import([self._line("LOJA X 03/10", "100.00", 3, 10)])
        gasto = Gasto.objects.get()
        self.assertEqual(gasto.descricao, "LOJA X")
        self.assertEqual(gasto.valor_total, Decimal("1000.00"))
        self.assertEqual(gasto.valor_parcela, Decimal("100.00"))
        parcelas = gasto.parcelas_projetadas()
        self.assertEqual([p["parcela"] for p in parcelas], list(range(3, 11)))
        self.assertEqual(parcelas[-1]["competencia"], "09/2027")
        self.assertEqual(self.cartao.total_fatura(2027, 9), Decimal("100.00"))

    def test_reimport_same_invoice_creates_nothing(self):
        lines = [
            self._line("Café", "8.00"),
            self._line("Café", "8.00"),
            self._line("LOJA X 03/10", "100.00", 3, 10),
        ]
        first = self._import(lines)
        self.assertEqual(first.imported_count, 3)
        second = self._import(
            [
                self._line("CAFE", "8.00"),
                self._line("cafe", "8.00"),
                self._line("Loja X - Parcela 3 de 10", "100.00", 3, 10),
            ]
        )
        self.assertEqual((second.imported_count, second.ignored_count), (0, 3))
        self.assertEqual(Gasto.objects.count(), 3)

    def test_next_invoice_installment_matches_existing_purchase(self):
        self._import([self._line("LOJA X 03/10", "100.00", 3, 10)])
        result = self._import(
            [
                self._line("LOJA X 04/10", "100.00", 4, 10),
                self._line("Café", "8.00", day="2026-12-01"),
            ]
        )
        self.assertEqual(result.imported_count, 1)
        self.assertEqual(Gasto.objects.filter(descricao="LOJA X").count(), 1)
        self.assertEqual(Gasto.objects.get(descricao="LOJA X").parcela_atual, 3)

    def test_older_invoice_imported_later_extends_projection_back(self):
        self._import([self._line("LOJA X 04/10", "100.00", 4, 10)])
        self._import([self._line("LOJA X 03/10", "100.00", 3, 10)])
        gasto = Gasto.objects.get()
        self.assertEqual(gasto.parcela_atual, 3)

    def test_new_identical_purchase_is_still_imported(self):
        self._import([self._line("Café", "8.00")])
        result = self._import([self._line("Café", "8.00"), self._line("Café", "8.00")])
        self.assertEqual(result.imported_count, 1)
        self.assertEqual(Gasto.objects.count(), 2)
