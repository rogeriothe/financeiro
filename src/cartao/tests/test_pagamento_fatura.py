from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cartao.models import PAGAMENTO_FATURA_CATEGORIA, Cartao, Gasto, PagamentoFatura
from core.models import Category
from entries.models import Entry


class LancarPagamentoFaturaTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="tester",
            password="senha-forte-123",
        )
        self.client.force_login(self.user)
        self.categoria = Category.objects.create(description="Transporte")
        self.cartao = Cartao.objects.create(
            nome_apelido="Inter",
            dia_fechamento=15,
            dia_vencimento=22,
            limite_total=Decimal("4000.00"),
        )
        # Compra depois do fechamento: parcelas em 02/2026 e 03/2026.
        self.gasto = Gasto.objects.create(
            cartao=self.cartao,
            categoria=self.categoria,
            descricao="Uber",
            data_compra=timezone.make_aware(datetime(2026, 1, 20, 9, 0)),
            valor_total=Decimal("60.00"),
            parcela_atual=1,
            total_parcelas=2,
        )

    def _fatura(self, competencia: str = "02/2026"):
        return self.client.get(
            reverse("cartao:fatura_list"),
            {"cartao": self.cartao.pk, "competencia": competencia},
        )

    def _lancar(self, competencia: str = "02/2026", cartao=None):
        return self.client.post(
            reverse("cartao:fatura_lancar_pagamento"),
            {
                "cartao": self.cartao.pk if cartao is None else cartao,
                "competencia": competencia,
            },
        )

    def test_fatura_shows_button(self) -> None:
        response = self._fatura()

        self.assertContains(response, "Lançar pagamento")
        self.assertNotContains(response, "Pagamento lançado")

    def test_creates_open_payable_entry_on_due_date(self) -> None:
        response = self._lancar()

        self.assertRedirects(
            response,
            reverse("cartao:fatura_list")
            + f"?cartao={self.cartao.pk}&competencia=02%2F2026",
            fetch_redirect_response=False,
        )
        entry = Entry.objects.get()
        self.assertEqual(entry.description, "Fatura Inter 02/2026")
        self.assertEqual(entry.original_value, Decimal("-30.00"))
        self.assertEqual(entry.due_date, date(2026, 2, 22))
        self.assertIsNone(entry.payment_date)
        self.assertEqual(entry.category.description, PAGAMENTO_FATURA_CATEGORIA)
        self.assertEqual(entry.forma_pagamento, Entry.PaymentMethod.BOLETO)
        pagamento = PagamentoFatura.objects.get()
        self.assertEqual((pagamento.ano, pagamento.mes), (2026, 2))
        self.assertEqual(pagamento.entry, entry)

        fatura = self._fatura()
        self.assertContains(fatura, "Pagamento lançado")
        self.assertContains(fatura, reverse("entries:edit", args=[entry.pk]))
        self.assertNotContains(fatura, 'id="fatura-lancar-pagamento"')

    def test_does_not_launch_twice(self) -> None:
        self._lancar()
        response = self._lancar()

        self.assertEqual(Entry.objects.count(), 1)
        messages = [str(m) for m in response.wsgi_request._messages]
        self.assertIn("O pagamento desta fatura já foi lançado.", messages)

    def test_empty_fatura_is_refused(self) -> None:
        self._lancar("06/2026")

        self.assertFalse(Entry.objects.exists())
        self.assertNotContains(self._fatura("06/2026"), "Lançar pagamento")

    def test_invalid_input(self) -> None:
        self.assertEqual(self._lancar(cartao="abc").status_code, 404)
        self._lancar("xx")
        self.assertFalse(Entry.objects.exists())

    def test_deleting_entry_frees_the_fatura(self) -> None:
        self._lancar()
        Entry.objects.get().delete()

        self.assertFalse(PagamentoFatura.objects.exists())
        self.assertContains(self._fatura(), "Lançar pagamento")

    def test_warns_when_fatura_total_changes(self) -> None:
        self._lancar()
        Gasto.objects.create(
            cartao=self.cartao,
            categoria=self.categoria,
            descricao="Padaria",
            data_compra=timezone.make_aware(datetime(2026, 2, 1, 9, 0)),
            valor_total=Decimal("10.00"),
        )

        self.assertContains(self._fatura(), "mas a fatura soma hoje R$ 40,00")

    def test_projection_counts_launched_fatura_once(self) -> None:
        self._lancar()
        with patch(
            "financeiro_project.views.timezone.localdate",
            return_value=date(2026, 2, 1),
        ):
            response = self.client.get(reverse("dashboard"), {"tab": "insights"})

        projecao = response.context["projecao"]
        # 02/2026 entra pelo lançamento; 03/2026 ainda pelas parcelas.
        self.assertEqual(projecao["saidas"], Decimal("30.00"))
        self.assertEqual(projecao["cartao"], Decimal("30.00"))
