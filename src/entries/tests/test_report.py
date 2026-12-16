from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pymupdf
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Category
from entries.models import CostCenter, Entry


class EntryReportTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u", password="p"))
        self.url = reverse("entries:print")
        self.category = Category.objects.create(description="Alimentação")
        self.center = CostCenter.objects.create(description="Operação")
        self._entry("Aluguel", "-1500.00", cost_center=self.center)
        self._entry("Venda & <b>troca</b>", "200.00", due_date=date(2027, 3, 1))

    def _entry(self, description: str, value: str, **kwargs) -> Entry:
        return Entry.objects.create(
            description=description,
            category=self.category,
            original_value=Decimal(value),
            **{"due_date": timezone.localdate() - timedelta(days=1), **kwargs},
        )

    def _pages(self, **params) -> list[str]:
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        with pymupdf.open(stream=response.content, filetype="pdf") as document:
            return [" ".join(page.get_text().split()) for page in document]

    def test_requires_login(self) -> None:
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_button_submits_current_filter(self) -> None:
        response = self.client.get(reverse("entries:list"))
        self.assertContains(response, f'formaction="{self.url}"')

    def test_without_filters_lists_everything(self) -> None:
        text = self._pages()[0]
        self.assertIn("Sem filtros", text)
        self.assertIn("2 registros", text)
        self.assertIn("Aluguel", text)
        self.assertIn("Venda & <b>troca</b>", text)
        self.assertIn("R$ 1.500,00", text)
        self.assertIn("Resultado · previsto -R$ 1.300,00", text)
        self.assertIn("Vencido", text)

    def test_respects_filters_and_describes_them(self) -> None:
        text = self._pages(
            status="open", kind="pagar", cost_center=self.center.pk, q="alug"
        )[0]
        for expected in (
            "Busca: alug",
            "Status: Em aberto",
            "Tipo: Pagar",
            "Centro de custo: Operação",
            "1 registro",
            "Aluguel",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("Venda", text)

    def test_month_filter(self) -> None:
        text = self._pages(month="2027-03")[0]
        self.assertIn("Vencimento: Mar/2027", text)
        self.assertNotIn("Aluguel", text)

    def test_empty_result(self) -> None:
        self.assertIn("Nenhum lançamento encontrado", self._pages(q="nada")[0])

    def test_all_pages_are_printed(self) -> None:
        for number in range(60):
            self._entry(f"Conta {number:02d}", "-1.00")
        pages = self._pages()
        self.assertGreater(len(pages), 1)
        self.assertIn("Conta 59", " ".join(pages))
        for number, page in enumerate(pages, start=1):
            self.assertIn(f"Página {number} de {len(pages)}", page)
        self.assertIn("Descrição", pages[1])
