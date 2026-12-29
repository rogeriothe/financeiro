from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Category
from entries.models import CostCenter, Entry


class CloneEntryTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u", password="p"))
        self.entry = Entry.objects.create(
            description="Aluguel",
            category=Category.objects.create(description="Moradia"),
            cost_center=CostCenter.objects.create(description="Casa"),
            forma_pagamento=Entry.PaymentMethod.BOLETO,
            due_date=date(2026, 12, 10),
            original_value=Decimal("-1500.00"),
            received_value=Decimal("-1500.00"),
            payment_date=date(2026, 12, 9),
            fatura="entries/faturas/aluguel.pdf",
        )
        self.url = reverse("entries:clone", args=[self.entry.pk])

    def test_opens_prefilled_create_form_without_saving(self) -> None:
        response = self.client.get(self.url)

        self.assertContains(response, 'data-start-visible="true"')
        self.assertContains(response, "Clonar lançamento")
        self.assertEqual(response.context["form_action"], reverse("entries:create"))
        values = response.context["form_values"]
        self.assertEqual(values["description"], "Aluguel")
        self.assertEqual(values["category"], str(self.entry.category_id))
        self.assertEqual(values["cost_center"], str(self.entry.cost_center_id))
        self.assertEqual(values["forma_pagamento"], "Boleto")
        self.assertEqual(values["due_date"], "2026-12-10")
        self.assertEqual(values["tipo_lancamento"], "pagar")
        self.assertEqual(values["original_value"], "1500.00")
        self.assertEqual(Entry.objects.count(), 1)

    def test_payment_and_attachments_are_not_copied(self) -> None:
        response = self.client.get(self.url)

        values = response.context["form_values"]
        self.assertEqual(values["received_value"], "")
        self.assertEqual(values["payment_date"], "")
        self.assertNotContains(response, "Ver arquivo atual")

    def test_receivable_keeps_kind(self) -> None:
        Entry.objects.filter(pk=self.entry.pk).update(original_value=Decimal("80.00"))
        values = self.client.get(self.url).context["form_values"]
        self.assertEqual(values["tipo_lancamento"], "receber")
        self.assertEqual(values["original_value"], "80.00")

    def test_saving_creates_new_entry_and_keeps_original(self) -> None:
        context = self.client.get(self.url).context
        values = {**context["form_values"], "due_date": "2027-01-10"}
        for name in ("fatura", "comprovante", "repetir"):
            values.pop(name)

        response = self.client.post(context["form_action"], values)

        self.assertEqual(response.status_code, 302)
        clone = Entry.objects.exclude(pk=self.entry.pk).get()
        self.assertEqual(clone.due_date, date(2027, 1, 10))
        self.assertEqual(clone.original_value, Decimal("-1500.00"))
        self.assertIsNone(clone.payment_date)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.due_date, date(2026, 12, 10))
        self.assertEqual(self.entry.payment_date, date(2026, 12, 9))

    def test_list_filter_is_preserved(self) -> None:
        listing = self.client.get(reverse("entries:list"), {"q": "Alu"})
        self.assertContains(listing, f'href="{self.url}?q=Alu"')
        response = self.client.get(self.url, {"q": "Alu"})
        self.assertEqual(
            response.context["current_entries_url"], reverse("entries:list") + "?q=Alu"
        )
