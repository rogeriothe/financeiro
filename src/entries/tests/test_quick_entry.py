from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Category
from entries.models import Entry


class QuickEntryViewTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user("u", password="p")
        self.client.force_login(self.user)
        self.category = Category.objects.create(description="Alimentação")
        self.url = reverse("entries:quick")
        self.payload = {
            "description": "Padaria",
            "original_value": "12.50",
            "tipo_lancamento": "pagar",
            "forma_pagamento": "PIX",
            "category": self.category.pk,
            "due_date": "2026-10-30",
        }

    def test_requires_login(self) -> None:
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_get_renders_form_with_today(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="quick-entry"')

    def test_creates_open_payable(self) -> None:
        response = self.client.post(self.url, self.payload)
        self.assertRedirects(response, self.url)
        entry = Entry.objects.get()
        self.assertEqual(entry.original_value, Decimal("-12.50"))
        self.assertIsNone(entry.payment_date)

    def test_accepts_boleto(self) -> None:
        self.assertContains(self.client.get(self.url), 'value="Boleto"')
        self.client.post(self.url, {**self.payload, "forma_pagamento": "Boleto"})
        self.assertEqual(Entry.objects.get().forma_pagamento, "Boleto")

    def test_pago_settles_entry(self) -> None:
        self.client.post(self.url, {**self.payload, "tipo_lancamento": "receber", "pago": "on"})
        entry = Entry.objects.get()
        self.assertEqual(entry.received_value, Decimal("12.50"))
        self.assertEqual(entry.payment_date, date(2026, 10, 30))

    def test_invalid_returns_400(self) -> None:
        response = self.client.post(self.url, {**self.payload, "original_value": "0"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Entry.objects.exists())
