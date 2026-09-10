from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse

from core.models import Category
from entries.forms import InboxLinkEntryForm
from entries.models import CostCenter, Entry, InboxItem
from entries.services.inbox import (
    InboxAlreadyImportedError,
    InboxEntryAlreadyLinkedError,
    InboxValidationError,
    link_inbox_item_to_entry,
    link_initial_from_item,
    open_entries_for_link,
    suggest_entry_for_item,
)
from entries.tests.utils import TempMediaMixin


class InboxLinkServiceTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Alimentação")
        self.cost_center = CostCenter.objects.create(description="Casa")
        self.item = InboxItem.objects.create(
            source=InboxItem.Source.TELEGRAM,
            description="Padaria Central",
            amount=Decimal("35.90"),
            transaction_date=date(2026, 9, 8),
            transaction_type=InboxItem.TransactionType.EXPENSE,
            payment_method=Entry.PaymentMethod.PIX,
            category=self.category,
            telegram_chat_id=1,
            telegram_message_id=1,
        )
        self.item.attachment.save("comprovante.pdf", ContentFile(b"%PDF-1.4 fake"), save=True)
        self.entry = Entry.objects.create(
            description="Padaria Central",
            category=self.category,
            cost_center=self.cost_center,
            due_date=date(2026, 9, 8),
            original_value=Decimal("-35.90"),
        )

    def _form(self, **overrides) -> InboxLinkEntryForm:
        data = {
            "entry": self.entry.pk,
            "payment_date": "2026-09-08",
            "received_value": "35.90",
        }
        data.update(overrides)
        return InboxLinkEntryForm(data, queryset=open_entries_for_link())

    def test_link_settles_entry_with_sign_from_entry(self) -> None:
        entry = link_inbox_item_to_entry(self.item, form=self._form())

        self.assertEqual(entry.received_value, Decimal("-35.90"))
        self.assertEqual(entry.payment_date, date(2026, 9, 8))
        self.assertEqual(entry.status, "Liquidado")
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, InboxItem.Status.IMPORTED)
        self.assertEqual(self.item.imported_entry, entry)
        self.assertIsNotNone(self.item.imported_at)

    def test_link_keeps_positive_sign_for_receivable(self) -> None:
        receivable = Entry.objects.create(
            description="Aluguel recebido",
            category=self.category,
            due_date=date(2026, 9, 8),
            original_value=Decimal("35.90"),
        )
        entry = link_inbox_item_to_entry(self.item, form=self._form(entry=receivable.pk))
        self.assertEqual(entry.received_value, Decimal("35.90"))

    def test_link_copies_receipt_and_keeps_inbox_file(self) -> None:
        entry = link_inbox_item_to_entry(self.item, form=self._form())

        self.assertTrue(entry.comprovante)
        entry.comprovante.open("rb")
        try:
            self.assertEqual(entry.comprovante.read(), b"%PDF-1.4 fake")
        finally:
            entry.comprovante.close()
        self.item.refresh_from_db()
        self.assertTrue(self.item.attachment)
        self.assertNotEqual(self.item.attachment.name, entry.comprovante.name)

    def test_link_does_not_overwrite_existing_receipt(self) -> None:
        self.entry.comprovante.save("antigo.pdf", ContentFile(b"%PDF-1.4 antigo"), save=True)

        entry = link_inbox_item_to_entry(self.item, form=self._form())

        entry.comprovante.open("rb")
        try:
            self.assertEqual(entry.comprovante.read(), b"%PDF-1.4 antigo")
        finally:
            entry.comprovante.close()

    def test_second_link_of_same_item_is_blocked(self) -> None:
        link_inbox_item_to_entry(self.item, form=self._form())
        self.item.refresh_from_db()

        with self.assertRaises(InboxAlreadyImportedError):
            link_inbox_item_to_entry(self.item, form=self._form())

    def test_entry_already_linked_is_rejected(self) -> None:
        link_inbox_item_to_entry(self.item, form=self._form())
        other = InboxItem.objects.create(
            description="Outro comprovante",
            amount=Decimal("35.90"),
            transaction_date=date(2026, 9, 8),
            transaction_type=InboxItem.TransactionType.EXPENSE,
        )
        form = InboxLinkEntryForm(
            {
                "entry": self.entry.pk,
                "payment_date": "2026-09-08",
                "received_value": "35.90",
            },
            # A liquidação tira o lançamento do queryset padrão; forçamos para
            # garantir que o serviço também barra a corrida.
            queryset=Entry.objects.all(),
        )
        with self.assertRaises(InboxEntryAlreadyLinkedError):
            link_inbox_item_to_entry(other, form=form)

    def test_invalid_form_changes_nothing(self) -> None:
        with self.assertRaises(InboxValidationError):
            link_inbox_item_to_entry(self.item, form=self._form(received_value=""))

        self.entry.refresh_from_db()
        self.item.refresh_from_db()
        self.assertIsNone(self.entry.payment_date)
        self.assertEqual(self.item.status, InboxItem.Status.PENDING)

    def test_open_entries_exclude_settled_and_already_linked(self) -> None:
        settled = Entry.objects.create(
            description="Já pago",
            category=self.category,
            due_date=date(2026, 9, 1),
            original_value=Decimal("-10.00"),
            received_value=Decimal("-10.00"),
            payment_date=date(2026, 9, 1),
        )
        linked = Entry.objects.create(
            description="Vinculado",
            category=self.category,
            due_date=date(2026, 9, 2),
            original_value=Decimal("-20.00"),
        )
        InboxItem.objects.create(
            description="Item vinculado",
            status=InboxItem.Status.IMPORTED,
            imported_entry=linked,
        )

        open_entries = list(open_entries_for_link())
        self.assertIn(self.entry, open_entries)
        self.assertNotIn(settled, open_entries)
        self.assertNotIn(linked, open_entries)

    def test_suggestion_matches_same_signed_amount_near_date(self) -> None:
        self.assertEqual(suggest_entry_for_item(self.item), self.entry)

    def test_suggestion_ignores_opposite_sign(self) -> None:
        self.entry.original_value = Decimal("35.90")
        self.entry.save(update_fields=["original_value"])
        self.assertIsNone(suggest_entry_for_item(self.item))

    def test_suggestion_ignores_distant_due_date(self) -> None:
        self.entry.due_date = date(2026, 10, 20)
        self.entry.save(update_fields=["due_date"])
        self.assertIsNone(suggest_entry_for_item(self.item))

    def test_link_initial_prefills_suggestion(self) -> None:
        initial = link_initial_from_item(self.item)
        self.assertEqual(initial["entry"], self.entry.pk)
        self.assertEqual(initial["payment_date"], date(2026, 9, 8))
        self.assertEqual(initial["received_value"], Decimal("35.90"))


class InboxLinkViewTests(TempMediaMixin, TestCase):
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
        self.entry = Entry.objects.create(
            description="Padaria Central",
            category=self.category,
            due_date=date(2026, 9, 8),
            original_value=Decimal("-35.90"),
        )
        self.url = reverse("entries:inbox_link", args=[self.item.pk])

    def _payload(self, **overrides) -> dict:
        data = {
            "entry": self.entry.pk,
            "payment_date": "2026-09-08",
            "received_value": "35.90",
        }
        data.update(overrides)
        return data

    def test_detail_offers_open_entries_with_suggestion_selected(self) -> None:
        response = self.client.get(reverse("entries:inbox_detail", args=[self.item.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["has_open_entries"])
        self.assertTrue(response.context["link_is_default"])
        self.assertEqual(response.context["link_form"].initial["entry"], self.entry.pk)
        self.assertContains(response, "Vincular a lançamento em aberto")

    def test_link_view_settles_entry_once(self) -> None:
        first = self.client.post(self.url, self._payload(), follow=True)
        second = self.client.post(self.url, self._payload(), follow=True)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.entry.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.entry.received_value, Decimal("-35.90"))
        self.assertEqual(self.entry.payment_date, date(2026, 9, 8))
        self.assertEqual(self.item.imported_entry, self.entry)
        self.assertEqual(Entry.objects.count(), 1)

    def test_link_view_with_invalid_data_returns_400(self) -> None:
        response = self.client.post(self.url, self._payload(entry=""))

        self.assertEqual(response.status_code, 400)
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.payment_date)

    def test_link_view_rejects_settled_entry(self) -> None:
        self.entry.mark_as_paid()

        response = self.client.post(self.url, self._payload())

        self.assertEqual(response.status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, InboxItem.Status.PENDING)

    def test_detail_without_open_entries_defaults_to_create_tab(self) -> None:
        self.entry.delete()

        response = self.client.get(reverse("entries:inbox_detail", args=[self.item.pk]))

        self.assertFalse(response.context["has_open_entries"])
        self.assertFalse(response.context["link_is_default"])
        self.assertContains(response, "Não há lançamentos em aberto")

    def test_link_requires_login(self) -> None:
        self.client.logout()
        response = self.client.post(self.url, self._payload())
        self.assertEqual(response.status_code, 302)
