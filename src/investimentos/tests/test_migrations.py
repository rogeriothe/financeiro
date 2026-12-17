from __future__ import annotations

from datetime import date
from importlib import import_module

from django.apps import apps
from django.test import TestCase

from core.models import Account
from investimentos.models import InvestmentMovement, InvestmentType


class LinkDefaultAccountTests(TestCase):
    def test_links_only_movements_that_use_account(self) -> None:
        tipo = InvestmentType.objects.create(name="CDB")
        other = Account.objects.create(name="Corrente")

        def create(kind: str, account: Account | None = None) -> InvestmentMovement:
            return InvestmentMovement.objects.create(
                investment_type=tipo,
                account=account,
                kind=kind,
                date=date(2026, 1, 1),
                amount=1,
            )

        aporte, resgate = create("aporte"), create("resgate")
        rendimento, linked = create("rendimento"), create("aporte", other)
        migration = import_module("investimentos.migrations.0003_link_default_account")
        migration._link_default(apps, None)

        wallet = Account.objects.get(is_default=True)
        for movement, expected in (
            (aporte, wallet),
            (resgate, wallet),
            (rendimento, None),
            (linked, other),
        ):
            movement.refresh_from_db()
            self.assertEqual(movement.account, expected)
