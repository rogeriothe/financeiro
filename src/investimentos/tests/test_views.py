from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Account
from investimentos.models import InvestmentMovement, InvestmentType


class InvestmentViewTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.tipo = InvestmentType.objects.create(name="CDB")
        self.account = Account.objects.get(is_default=True)
        self.url = reverse("investimentos:index")

    def _post(self, kind: str, amount: str, **extra: object):
        return self.client.post(
            reverse("investimentos:mov_create"),
            {
                "investment_type_id": self.tipo.pk,
                "kind": kind,
                "date": "2026-01-10",
                "amount": amount,
                "notes": "",
                "account": self.account.pk,
                **extra,
            },
            follow=True,
        )

    def test_requires_login(self) -> None:
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_totals(self) -> None:
        self._post("aporte", "1000")
        self._post("resgate", "-200")
        self._post("rendimento", "-50")
        context = self.client.get(self.url).context
        self.assertEqual(context["total_capital_liquido"], Decimal("800.00"))
        self.assertEqual(context["saldo_total"], Decimal("750.00"))
        self.assertEqual(context["rentabilidade_geral_pct"], Decimal("-5.00"))
        self.assertEqual(context["evolution_patrimonio"][-1], 750.0)

    def test_types_are_listed_alphabetically(self) -> None:
        for name in ("Tesouro", "Ações"):
            InvestmentType.objects.create(name=name)
        names = [item.name for item in self.client.get(self.url).context["summaries"]]
        self.assertEqual(names, ["Ações", "CDB", "Tesouro"])

    def test_zero_amount_is_rejected(self) -> None:
        self._post("aporte", "0")
        self.assertFalse(InvestmentMovement.objects.exists())

    def test_type_name_is_unique_ignoring_case(self) -> None:
        self.client.post(reverse("investimentos:tipo_create"), {"name": "cdb"})
        self.assertEqual(InvestmentType.objects.count(), 1)

    def test_type_with_movements_is_not_deleted(self) -> None:
        InvestmentMovement.objects.create(
            investment_type=self.tipo, kind="aporte", date=date(2026, 1, 1), amount=1
        )
        response = self.client.post(
            reverse("investimentos:tipo_delete", args=[self.tipo.pk]), follow=True
        )
        self.assertContains(response, "Não é possível excluir")
        self.assertTrue(InvestmentType.objects.exists())

    def test_edit_moves_movement_to_another_type(self) -> None:
        self._post("aporte", "10")
        movement = InvestmentMovement.objects.get()
        other = InvestmentType.objects.create(name="Tesouro")
        account = Account.objects.create(name="Corrente", bank="Inter")
        self.client.post(
            reverse("investimentos:mov_edit", args=[movement.pk]),
            {
                "investment_type_id": other.pk,
                "account": account.pk,
                "kind": "aporte",
                "date": "2026-02-01",
                "amount": "20",
            },
        )
        movement.refresh_from_db()
        self.assertEqual(movement.investment_type, other)
        self.assertEqual(movement.account, account)
        self.assertEqual(movement.amount, Decimal("20.00"))

    def test_account_is_required_for_aporte_and_resgate(self) -> None:
        for kind in ("aporte", "resgate"):
            for account in ("", "999999"):
                with self.subTest(kind, account=account):
                    response = self._post(kind, "10", account=account)
                    self.assertContains(response, "Selecione uma conta válida.")
        self.assertFalse(InvestmentMovement.objects.exists())

    def test_rendimento_never_keeps_account(self) -> None:
        self._post("rendimento", "10")
        self._post("rendimento", "10", account="")
        accounts = InvestmentMovement.objects.values_list("account", flat=True)
        self.assertEqual(list(accounts), [None, None])

    def test_account_is_shown_and_preselected(self) -> None:
        self._post("aporte", "10")
        response = self.client.get(self.url)
        self.assertContains(response, '<td class="small">Carteira</td>', html=True)
        self.assertContains(
            response,
            f'<option value="{self.account.pk}" selected>Carteira</option>',
            html=True,
        )
