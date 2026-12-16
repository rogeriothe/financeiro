from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Category
from entries.models import Entry


class RepeatedEntryTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u", password="p"))
        self.category = Category.objects.create(description="Serviços")
        self.url = reverse("entries:create")
        self.payload = {
            "description": "Curso",
            "category": self.category.pk,
            "forma_pagamento": "PIX",
            "due_date": "2026-12-16",
            "tipo_lancamento": "pagar",
            "original_value": "100.00",
            # O navegador envia estes campos mesmo com a opção desligada.
            "repeat_count": "12",
            "repeat_interval": "mensal",
            "repeat_value_mode": "parcela",
        }

    def _create(self, **overrides):
        return self.client.post(self.url, {**self.payload, "repetir": "on", **overrides})

    def _entries(self) -> list[Entry]:
        return list(Entry.objects.order_by("due_date"))

    def test_without_repeat_creates_single_entry(self) -> None:
        self.client.post(self.url, {**self.payload, "repeat_count": ""})
        self.assertEqual(Entry.objects.get().description, "Curso")

    def test_twelve_monthly_installments(self) -> None:
        self.assertEqual(self._create().status_code, 302)
        entries = self._entries()
        self.assertEqual(len(entries), 12)
        self.assertEqual(entries[0].description, "Curso (1/12)")
        self.assertEqual(entries[-1].description, "Curso (12/12)")
        self.assertEqual(entries[-1].due_date, date(2027, 11, 16))
        self.assertEqual({e.original_value for e in entries}, {Decimal("-100.00")})

    def test_end_of_month_keeps_original_day(self) -> None:
        self._create(due_date="2027-01-31", repeat_count="3")
        self.assertEqual(
            [e.due_date for e in self._entries()],
            [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)],
        )

    def test_weekly_interval(self) -> None:
        self._create(repeat_count="2", repeat_interval="semanal")
        self.assertEqual(self._entries()[1].due_date, date(2026, 12, 23))

    def test_total_is_split_without_losing_cents(self) -> None:
        self._create(repeat_count="3", repeat_value_mode="total")
        self.assertEqual(
            [e.original_value for e in self._entries()],
            [Decimal("-33.34"), Decimal("-33.33"), Decimal("-33.33")],
        )

    def test_payment_and_attachment_only_on_first(self) -> None:
        with override_settings(
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
                },
            }
        ):
            self._create(
                repeat_count="2",
                received_value="100.00",
                payment_date="2026-12-16",
                fatura=SimpleUploadedFile("f.pdf", b"%PDF-1.7\n"),
            )
        first, second = self._entries()
        self.assertEqual(first.received_value, Decimal("-100.00"))
        self.assertTrue(first.fatura)
        self.assertIsNone(second.payment_date)
        self.assertIsNone(second.received_value)
        self.assertFalse(second.fatura)

    def test_invalid_repeats_create_nothing(self) -> None:
        for overrides in (
            {"repeat_count": ""},
            {"repeat_count": "1"},
            {"repeat_count": "121"},
            {"repeat_interval": "diario"},
            {"due_date": "9999-12-01"},
            {"description": "x" * 250},
            {"original_value": "0.05", "repeat_value_mode": "total"},
        ):
            with self.subTest(overrides):
                self.assertEqual(self._create(**overrides).status_code, 400)
                self.assertFalse(Entry.objects.exists())

    def test_repeat_section_hidden_when_editing(self) -> None:
        self.assertContains(self.client.get(reverse("entries:list")), 'id="id_repetir"')
        self._create(repeat_count="2")
        pk = self._entries()[0].pk
        response = self.client.get(reverse("entries:edit", args=[pk]))
        self.assertContains(response, 'class="mb-3 border rounded p-3" hidden')
