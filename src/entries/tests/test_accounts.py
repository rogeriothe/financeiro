from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core.models import Account
from investimentos.models import InvestmentMovement, InvestmentType


class AccountViewTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.wallet = Account.objects.get(is_default=True)
        self.list_url = reverse("entries:account_list")
        self.create_url = reverse("entries:account_create")

    def _data(self, **kwargs: str) -> dict[str, str]:
        return {"name": "Corrente", "bank": "", "initial_balance": "0", **kwargs}

    def test_requires_login(self) -> None:
        self.client.logout()
        self.assertIn("/login/", self.client.get(self.list_url).url)
        self.client.post(self.create_url, self._data())
        self.assertEqual(Account.objects.count(), 1)

    def test_default_account_exists_and_is_protected(self) -> None:
        self.assertEqual(self.wallet.name, "Carteira")
        delete_url = reverse("entries:account_delete", args=[self.wallet.pk])
        response = self.client.post(delete_url, follow=True)
        self.assertContains(response, "não pode ser excluída")
        self.assertNotContains(response, f'action="{delete_url}"')
        self.assertTrue(Account.objects.filter(pk=self.wallet.pk).exists())

    def test_only_one_default_account(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Account.objects.create(name="Outra", is_default=True)

    def test_crud(self) -> None:
        self.assertRedirects(
            self.client.post(
                self.create_url, self._data(bank="Inter", initial_balance="-10.50")
            ),
            self.list_url,
        )
        account = Account.objects.get(name="Corrente")
        self.assertEqual(account.bank, "Inter")
        self.assertEqual(account.initial_balance, Decimal("-10.50"))
        self.assertFalse(account.is_default)

        edit_url = reverse("entries:account_edit", args=[account.pk])
        self.assertContains(self.client.get(edit_url), 'value="-10.50"')
        self.client.post(edit_url, self._data(name="Poupança"))
        account.refresh_from_db()
        self.assertEqual((account.name, account.bank), ("Poupança", ""))

        delete_url = reverse("entries:account_delete", args=[account.pk])
        self.assertEqual(self.client.get(delete_url).status_code, 405)
        self.client.post(delete_url)
        self.assertFalse(Account.objects.filter(pk=account.pk).exists())

    def test_rejects_invalid_data(self) -> None:
        for invalid in (
            {"name": ""},
            {"name": "carteira"},
            {"initial_balance": ""},
            {"initial_balance": "abc"},
        ):
            with self.subTest(invalid):
                response = self.client.post(self.create_url, self._data(**invalid))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(Account.objects.count(), 1)

    def test_balance_and_protection_when_in_use(self) -> None:
        account = Account.objects.create(name="Corrente", initial_balance=1000)
        tipo = InvestmentType.objects.create(name="CDB")
        for kind, amount in (("aporte", 300), ("aporte", 100), ("resgate", 50)):
            InvestmentMovement.objects.create(
                investment_type=tipo,
                account=account,
                kind=kind,
                date=date(2026, 1, 1),
                amount=amount,
            )
        response = self.client.post(
            reverse("entries:account_delete", args=[account.pk]), follow=True
        )
        self.assertContains(response, "Não é possível excluir")
        balances = {item.name: item.balance for item in response.context["accounts"]}
        self.assertEqual(
            balances, {"Carteira": Decimal("0.00"), "Corrente": Decimal("650.00")}
        )
