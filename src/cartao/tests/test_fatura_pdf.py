from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from cartao.models import Cartao, FaturaPdf, Gasto
from cartao.services import InvoiceExtractor, InvoiceImportService

MEDIA = tempfile.mkdtemp(prefix="cartao-pdf-tests-")
PDF = b"%PDF-1.4 fatura de teste"
LINE = {
    "date": "2026-11-20",
    "description": "LOJA X 01/03",
    "value": "50.00",
    "category": "",
    "cost_center": "",
    "installment_current": 1,
    "installment_total": 3,
    "observation": "",
}


class _FakeProvider:
    provider_label = "Fake"
    model_name = "fake"

    def generate_json(self, **kwargs):
        return [LINE]


def _service() -> InvoiceImportService:
    service = InvoiceImportService(extractor=InvoiceExtractor(provider=_FakeProvider()))
    service._prepare_pdf = lambda uploaded_file: b"pdf"  # type: ignore[method-assign]
    return service


@override_settings(MEDIA_ROOT=MEDIA, INBOX_TASKS_EAGER=True)
class FaturaPdfTests(TestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.cartao = Cartao.objects.create(
            nome_apelido="Visa",
            dia_fechamento=5,
            dia_vencimento=12,
            limite_total=Decimal("5000.00"),
        )

    def _import(self, content: bytes = PDF, name: str = "fatura-nov.pdf"):
        with patch("cartao.views.InvoiceImportService", return_value=_service()):
            return self.client.post(
                reverse("cartao:gasto_import"),
                {
                    "cartao": self.cartao.pk,
                    "pdf_file": SimpleUploadedFile(name, content, "application/pdf"),
                },
                follow=True,
            )

    def test_import_stores_pdf_and_links_gastos(self) -> None:
        self._import()
        fatura_pdf = FaturaPdf.objects.get()
        self.assertEqual(fatura_pdf.cartao, self.cartao)
        self.assertEqual(fatura_pdf.nome_original, "fatura-nov.pdf")
        self.assertEqual(fatura_pdf.tamanho, len(PDF))
        self.assertTrue(
            fatura_pdf.arquivo.name.startswith(f"faturas/{self.cartao.pk}/")
        )
        self.assertEqual(Path(fatura_pdf.arquivo.path).read_bytes(), PDF)
        self.assertEqual(fatura_pdf.gastos.count(), 3)

    def test_same_file_is_stored_once(self) -> None:
        self._import()
        self._import(name="outro-nome.pdf")
        self.assertEqual(FaturaPdf.objects.count(), 1)
        self.assertEqual(Gasto.objects.count(), 3)
        self._import(PDF + b" dezembro", "fatura-dez.pdf")
        self.assertEqual(FaturaPdf.objects.count(), 2)

    def test_fatura_page_lists_pdf_and_view_serves_it(self) -> None:
        self._import()
        fatura_pdf = FaturaPdf.objects.get()
        page = self.client.get(
            reverse("cartao:fatura_list"), {"cartao": self.cartao.pk}
        )
        self.assertContains(page, "fatura-nov.pdf")
        self.assertContains(page, "3 parcelas lançadas")
        response = self.client.get(
            reverse("cartao:fatura_pdf_view", args=[fatura_pdf.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("inline", response["Content-Disposition"])
        self.assertEqual(b"".join(response.streaming_content), PDF)

    def test_pdf_requires_login(self) -> None:
        self._import()
        fatura_pdf = FaturaPdf.objects.get()
        self.client.logout()
        response = self.client.get(
            reverse("cartao:fatura_pdf_view", args=[fatura_pdf.pk])
        )
        self.assertEqual(response.status_code, 302)

    def test_delete_pdf_keeps_gastos_and_removes_file(self) -> None:
        self._import()
        fatura_pdf = FaturaPdf.objects.get()
        path = Path(fatura_pdf.arquivo.path)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("cartao:fatura_pdf_delete", args=[fatura_pdf.pk]))
        self.assertFalse(FaturaPdf.objects.exists())
        self.assertFalse(path.exists())
        self.assertEqual(Gasto.objects.count(), 3)
        self.assertFalse(Gasto.objects.filter(fatura_pdf__isnull=False).exists())
