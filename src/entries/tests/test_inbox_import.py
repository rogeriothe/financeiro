from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse

from core.models import Category
from entries.forms import EntryForm
from entries.models import CostCenter, Entry, InboxItem
from entries.services.inbox import (
    InboxAlreadyImportedError,
    InboxValidationError,
    entry_initial_from_item,
    find_similar_entries,
    import_inbox_item,
)
from entries.tests.utils import TempMediaMixin


class InboxImportServiceTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Alimentação")
        self.cost_center = CostCenter.objects.create(description="Casa")
        self.item = InboxItem.objects.create(
            source=InboxItem.Source.TELEGRAM,
            description="Padaria Central",
            recipient_name="Padaria Central",
            amount=Decimal("35.90"),
            transaction_date=date(2026, 9, 8),
            transaction_type=InboxItem.TransactionType.EXPENSE,
            payment_method=Entry.PaymentMethod.PIX,
            category=self.category,
            cost_center=self.cost_center,
            telegram_chat_id=1,
            telegram_message_id=1,
        )
        self.item.attachment.save("comprovante.pdf", ContentFile(b"%PDF-1.4 fake"), save=True)

    def _form_data(self, **overrides) -> dict:
        data = {
            "description": "Padaria Central",
            "category": self.category.pk,
            "cost_center": self.cost_center.pk,
            "forma_pagamento": Entry.PaymentMethod.PIX,
            "due_date": "2026-09-08",
            "tipo_lancamento": EntryForm.PAY,
            "original_value": "35.90",
            "received_value": "35.90",
            "payment_date": "2026-09-08",
        }
        data.update(overrides)
        return data

    def test_import_creates_entry_with_negative_value_for_expense(self) -> None:
        entry = import_inbox_item(self.item, form=EntryForm(self._form_data()))

        self.assertEqual(entry.original_value, Decimal("-35.90"))
        self.assertEqual(entry.received_value, Decimal("-35.90"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, InboxItem.Status.IMPORTED)
        self.assertEqual(self.item.imported_entry, entry)
        self.assertIsNotNone(self.item.imported_at)

    def test_import_creates_entry_with_positive_value_for_income(self) -> None:
        entry = import_inbox_item(
            self.item,
            form=EntryForm(self._form_data(tipo_lancamento=EntryForm.RECEIVE)),
        )
        self.assertEqual(entry.original_value, Decimal("35.90"))

    def test_import_attaches_receipt_to_entry_and_keeps_inbox_file(self) -> None:
        entry = import_inbox_item(self.item, form=EntryForm(self._form_data()))

        self.assertTrue(entry.comprovante)
        entry.comprovante.open("rb")
        try:
            self.assertEqual(entry.comprovante.read(), b"%PDF-1.4 fake")
        finally:
            entry.comprovante.close()
        self.item.refresh_from_db()
        self.assertTrue(self.item.attachment)
        self.assertNotEqual(self.item.attachment.name, entry.comprovante.name)

    def test_second_import_is_blocked(self) -> None:
        import_inbox_item(self.item, form=EntryForm(self._form_data()))
        self.item.refresh_from_db()

        with self.assertRaises(InboxAlreadyImportedError):
            import_inbox_item(self.item, form=EntryForm(self._form_data()))
        self.assertEqual(Entry.objects.count(), 1)

    def test_invalid_form_rolls_back_and_creates_nothing(self) -> None:
        with self.assertRaises(InboxValidationError):
            import_inbox_item(self.item, form=EntryForm(self._form_data(description="")))

        self.assertEqual(Entry.objects.count(), 0)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, InboxItem.Status.PENDING)
        self.assertIsNone(self.item.imported_entry)

    def test_entry_initial_maps_inbox_fields(self) -> None:
        initial = entry_initial_from_item(self.item)
        self.assertEqual(initial["description"], "Padaria Central")
        self.assertEqual(initial["original_value"], Decimal("35.90"))
        self.assertEqual(initial["tipo_lancamento"], EntryForm.PAY)
        self.assertEqual(initial["due_date"], date(2026, 9, 8))
        self.assertEqual(initial["payment_date"], date(2026, 9, 8))
        self.assertEqual(initial["category"], self.category.pk)

    def test_find_similar_entries_detects_possible_duplicate(self) -> None:
        Entry.objects.create(
            description="Padaria Central",
            category=self.category,
            due_date=date(2026, 9, 8),
            original_value=Decimal("-35.90"),
        )
        self.assertEqual(len(find_similar_entries(self.item)), 1)


class InboxViewTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(username="ana", password="segredo123")
        self.client.force_login(self.user)
        self.category = Category.objects.create(description="Alimentação")
        self.item = InboxItem.objects.create(
            description="Padaria Central",
            amount=Decimal("35.90"),
            transaction_date=date(2026, 9, 8),
            transaction_type=InboxItem.TransactionType.EXPENSE,
            category=self.category,
        )

    def test_list_requires_login(self) -> None:
        self.client.logout()
        response = self.client.get(reverse("entries:inbox_list"))
        self.assertEqual(response.status_code, 302)

    def test_list_shows_pending_items(self) -> None:
        response = self.client.get(reverse("entries:inbox_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Padaria Central")

    def test_detail_prefills_entry_form(self) -> None:
        response = self.client.get(reverse("entries:inbox_detail", args=[self.item.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].initial["description"], "Padaria Central")

    def test_import_view_creates_entry_once(self) -> None:
        payload = {
            "description": "Padaria Central",
            "category": self.category.pk,
            "cost_center": "",
            "forma_pagamento": Entry.PaymentMethod.PIX,
            "due_date": "2026-09-08",
            "tipo_lancamento": EntryForm.PAY,
            "original_value": "35.90",
            "received_value": "",
            "payment_date": "",
        }
        url = reverse("entries:inbox_import", args=[self.item.pk])
        first = self.client.post(url, payload, follow=True)
        second = self.client.post(url, payload, follow=True)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(Entry.objects.count(), 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, InboxItem.Status.IMPORTED)

    def test_import_view_with_invalid_data_returns_400(self) -> None:
        response = self.client.post(
            reverse("entries:inbox_import", args=[self.item.pk]),
            {"description": ""},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Entry.objects.count(), 0)

    def test_discard_view_marks_item(self) -> None:
        self.client.post(reverse("entries:inbox_discard", args=[self.item.pk]))
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, InboxItem.Status.DISCARDED)

    def test_save_draft_marks_manual_edit(self) -> None:
        response = self.client.post(
            reverse("entries:inbox_save_draft", args=[self.item.pk]),
            {
                "description": "Padaria da esquina",
                "recipient_name": "Padaria",
                "amount": "40.00",
                "transaction_date": "2026-09-09",
                "transaction_type": InboxItem.TransactionType.EXPENSE,
                "payment_method": Entry.PaymentMethod.PIX,
                "category": self.category.pk,
                "cost_center": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.description, "Padaria da esquina")
        self.assertEqual(self.item.amount, Decimal("40.00"))
        self.assertTrue(self.item.is_manually_edited)

    def test_reprocess_is_blocked_after_manual_edit(self) -> None:
        self.client.post(
            reverse("entries:inbox_save_draft", args=[self.item.pk]),
            {
                "description": "Editado",
                "recipient_name": "",
                "amount": "40.00",
                "transaction_date": "2026-09-09",
                "transaction_type": InboxItem.TransactionType.EXPENSE,
                "payment_method": "",
                "category": "",
                "cost_center": "",
            },
        )
        response = self.client.post(
            reverse("entries:inbox_reprocess", args=[self.item.pk]),
            follow=True,
        )
        self.item.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.NOT_PROCESSED)
        self.assertEqual(self.item.description, "Editado")

    def test_menu_shows_pending_badge(self) -> None:
        response = self.client.get(reverse("entries:inbox_list"))
        self.assertEqual(response.context["inbox_pending_count"], 1)
