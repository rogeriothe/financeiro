from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import TestCase

from core.models import Category
from entries.models import CostCenter, Entry, InboxItem
from entries.services.inbox import create_inbox_item, discard_inbox_item, parse_money
from entries.tests.utils import TempMediaMixin


class InboxItemModelTests(TempMediaMixin, TestCase):
    def test_defaults(self) -> None:
        item = InboxItem.objects.create(source=InboxItem.Source.TELEGRAM)
        self.assertEqual(item.status, InboxItem.Status.PENDING)
        self.assertEqual(item.ai_status, InboxItem.AIStatus.NOT_PROCESSED)
        self.assertTrue(item.is_pending)
        self.assertFalse(item.is_imported)
        self.assertFalse(item.is_manually_edited)
        self.assertIsNotNone(item.received_at)

    def test_duplicated_telegram_message_is_rejected_by_constraint(self) -> None:
        InboxItem.objects.create(telegram_chat_id=10, telegram_message_id=99)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InboxItem.objects.create(telegram_chat_id=10, telegram_message_id=99)

    def test_items_without_telegram_ids_are_not_constrained(self) -> None:
        InboxItem.objects.create(source=InboxItem.Source.WEB)
        InboxItem.objects.create(source=InboxItem.Source.WEB)
        self.assertEqual(InboxItem.objects.count(), 2)

    def test_signed_amount_follows_transaction_type(self) -> None:
        expense = InboxItem(amount=Decimal("35.90"), transaction_type=InboxItem.TransactionType.EXPENSE)
        income = InboxItem(amount=Decimal("35.90"), transaction_type=InboxItem.TransactionType.INCOME)
        empty = InboxItem()
        self.assertEqual(expense.signed_amount, Decimal("-35.90"))
        self.assertEqual(income.signed_amount, Decimal("35.90"))
        self.assertIsNone(empty.signed_amount)

    def test_relation_with_entry(self) -> None:
        category = Category.objects.create(description="Alimentação")
        entry = Entry.objects.create(
            description="Padaria",
            category=category,
            due_date=date(2026, 9, 8),
            original_value=Decimal("-35.90"),
        )
        item = InboxItem.objects.create(imported_entry=entry, status=InboxItem.Status.IMPORTED)
        self.assertTrue(item.is_imported)
        self.assertEqual(entry.inbox_item, item)

    def test_discard_keeps_attachment(self) -> None:
        item, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 teste"),
            attachment_name="comprovante.pdf",
            telegram_chat_id=1,
            telegram_message_id=1,
        )
        discard_inbox_item(item)
        item.refresh_from_db()
        self.assertEqual(item.status, InboxItem.Status.DISCARDED)
        self.assertTrue(item.attachment)


class CreateInboxItemTests(TempMediaMixin, TestCase):
    def test_create_sets_mime_type_from_filename(self) -> None:
        item, created = create_inbox_item(
            source=InboxItem.Source.WEB,
            attachment=ContentFile(b"fake"),
            attachment_name="recibo.PNG",
            original_filename="recibo.PNG",
        )
        self.assertTrue(created)
        self.assertEqual(item.mime_type, "image/png")

    def test_create_is_idempotent_for_same_telegram_message(self) -> None:
        first, created_first = create_inbox_item(
            attachment=ContentFile(b"fake"),
            attachment_name="a.jpg",
            telegram_chat_id=5,
            telegram_message_id=7,
        )
        second, created_second = create_inbox_item(
            attachment=ContentFile(b"fake"),
            attachment_name="a.jpg",
            telegram_chat_id=5,
            telegram_message_id=7,
        )
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(InboxItem.objects.count(), 1)

    def test_create_accepts_suggested_fields(self) -> None:
        category = Category.objects.create(description="Combustível")
        cost_center = CostCenter.objects.create(description="Carro")
        item, _ = create_inbox_item(
            source=InboxItem.Source.API,
            external_id="abc-123",
            description="Posto Shell",
            amount=Decimal("120.00"),
            transaction_date=date(2026, 9, 8),
            category=category,
            cost_center=cost_center,
        )
        self.assertEqual(item.description, "Posto Shell")
        self.assertEqual(item.category, category)
        self.assertEqual(item.cost_center, cost_center)

    def test_create_is_idempotent_for_external_id(self) -> None:
        create_inbox_item(source=InboxItem.Source.API, external_id="dup")
        _, created = create_inbox_item(source=InboxItem.Source.API, external_id="dup")
        self.assertFalse(created)


class ParseMoneyTests(TestCase):
    def test_parses_common_formats(self) -> None:
        self.assertEqual(parse_money("R$ 1.234,56"), Decimal("1234.56"))
        self.assertEqual(parse_money("1,234.56"), Decimal("1234.56"))
        self.assertEqual(parse_money("1234.56"), Decimal("1234.56"))
        self.assertEqual(parse_money("35,90"), Decimal("35.90"))
        self.assertEqual(parse_money(-35.9), Decimal("35.9"))
        self.assertIsNone(parse_money("abc"))
        self.assertIsNone(parse_money(None))
