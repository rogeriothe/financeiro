from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from core.defaults import FALLBACK_LABEL
from core.models import Category
from entries.models import CostCenter, Entry, InboxItem
from entries.services.inbox import entry_initial_from_item, suggest_from_history


class FallbackTests(TestCase):
    def test_entry_without_cost_center_is_set_to_define_later(self) -> None:
        entry = Entry.objects.create(
            description="Internet",
            category=Category.objects.create(description="Serviços"),
            due_date=date(2026, 12, 10),
            original_value=Decimal("-120.00"),
        )
        self.assertEqual(entry.cost_center.description, FALLBACK_LABEL)
        self.assertEqual(CostCenter.objects.filter(description=FALLBACK_LABEL).count(), 1)

    def test_inbox_item_without_classification_suggests_define_later(self) -> None:
        item = InboxItem.objects.create(original_text="Pix para Fulano")
        initial = entry_initial_from_item(item)
        self.assertEqual(
            Category.objects.get(pk=initial["category"]).description, FALLBACK_LABEL
        )
        self.assertEqual(
            CostCenter.objects.get(pk=initial["cost_center"]).description,
            FALLBACK_LABEL,
        )

    def test_history_ignores_define_later(self) -> None:
        energia = Category.objects.create(description="Energia")
        for _ in range(3):
            Entry.objects.create(
                description="Conta de luz",
                category=energia,
                due_date=date(2026, 12, 10),
                original_value=Decimal("-90.00"),
            )
        suggestion = suggest_from_history(recipient_name="", description="Conta de luz")
        self.assertEqual(suggestion.category_id, energia.pk)
        self.assertIsNone(suggestion.cost_center_id)
