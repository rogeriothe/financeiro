from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Category
from entries.models import Entry


class EntrySortTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u", password="p"))
        category = Category.objects.create(description="Casa")
        for description, value, due_date, paid in (
            ("jan", "-30.00", date(2027, 1, 1), None),
            ("fev", "20.00", date(2027, 2, 1), None),
            ("dez", "-10.00", date(2026, 12, 30), None),
            ("pago", "-25.00", date(2026, 12, 15), date(2026, 12, 16)),
        ):
            Entry.objects.create(
                description=description,
                category=category,
                due_date=due_date,
                original_value=Decimal(value),
                received_value=Decimal(value) if paid else None,
                payment_date=paid,
            )

    def _order(self, **params) -> list[str]:
        response = self.client.get(reverse("entries:list"), params)
        return [entry.description for entry in response.context["entries"]]

    def test_default_is_chronological_by_due_date(self) -> None:
        Entry.objects.filter(description="jan").update(payment_date=date(2026, 12, 1))
        self.assertEqual(self._order(), ["pago", "dez", "jan", "fev"])

    def test_payment_date_keeps_open_entries_last_by_due_date(self) -> None:
        self.assertEqual(
            self._order(sort="payment_date", dir="desc"), ["pago", "dez", "jan", "fev"]
        )

    def test_ties_use_nearest_due_date(self) -> None:
        self.assertEqual(
            self._order(sort="category", dir="desc"), ["pago", "dez", "jan", "fev"]
        )

    def test_values_are_sorted_as_displayed(self) -> None:
        ascending = ["dez", "fev", "pago", "jan"]
        self.assertEqual(self._order(sort="original_value", dir="asc"), ascending)
        self.assertEqual(
            self._order(sort="original_value", dir="desc"), ascending[::-1]
        )

    def test_due_date_both_directions(self) -> None:
        ascending = ["pago", "dez", "jan", "fev"]
        self.assertEqual(self._order(sort="due_date", dir="asc"), ascending)
        self.assertEqual(self._order(sort="due_date", dir="desc"), ascending[::-1])
