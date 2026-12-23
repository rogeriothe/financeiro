from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from configuracoes.models import AppSettings
from core.ai import AIAttachment, GeminiProvider
from core.models import Category
from entries.forms import EntryForm, InboxLinkEntryForm
from entries.models import CostCenter, Entry, InboxAttachment, InboxItem
from entries.services import inbox_ai
from entries.services.inbox import (
    InboxAlreadyMergedError,
    InboxMergeError,
    InboxValidationError,
    create_inbox_item,
    default_entry_attachment_slots,
    discard_inbox_item,
    import_inbox_item,
    link_inbox_item_to_entry,
    mark_manually_edited,
    merge_inbox_items,
    open_entries_for_link,
)
from entries.tests.test_inbox_ai import _FakeProvider, _payload
from entries.tests.utils import TempMediaMixin


class InboxMergeServiceTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Serviços")
        now = timezone.now()
        self.boleto, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 boleto"),
            attachment_name="boleto.pdf",
            original_filename="boleto.pdf",
            mime_type="application/pdf",
            original_text="Boleto internet",
            received_at=now - timedelta(minutes=5),
            telegram_chat_id=10,
            telegram_message_id=100,
            description="Boleto parcial",
            amount=Decimal("120.00"),
            category=self.category,
        )
        self.comprovante, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 comprovante"),
            attachment_name="comprovante.pdf",
            original_filename="comprovante.pdf",
            mime_type="application/pdf",
            original_text="Comprovante pago hoje",
            received_at=now,
            telegram_chat_id=10,
            telegram_message_id=101,
            description="Comprovante parcial",
            amount=Decimal("120.00"),
        )

    def test_merge_two_pdf_drafts_combines_attachments_and_resets_suggestions(
        self,
    ) -> None:
        mark_manually_edited(self.boleto)

        primary = merge_inbox_items([self.comprovante.pk, self.boleto.pk])

        # O rascunho mais antigo (boleto) é escolhido como principal.
        self.assertEqual(primary.pk, self.boleto.pk)
        self.assertEqual(primary.status, InboxItem.Status.PENDING)
        self.assertEqual(primary.ai_status, InboxItem.AIStatus.PENDING)
        self.assertIsNone(primary.manually_edited_at)
        self.assertEqual(primary.description, "")
        self.assertIsNone(primary.amount)
        self.assertIsNone(primary.category_id)
        self.assertEqual(
            primary.original_text,
            "Boleto internet\n\nComprovante pago hoje",
        )

        slots = primary.get_attachments()
        self.assertEqual(len(slots), 2)
        self.assertEqual(slots[0].key, "primary")
        self.assertEqual(slots[0].filename, "boleto.pdf")
        self.assertEqual(slots[1].filename, "comprovante.pdf")
        self.assertEqual(
            slots[1].extra_attachment.source_inbox_item_id,
            self.comprovante.pk,
        )

        # O secundário vira MERGED, preserva o arquivo original e aponta para o principal.
        self.comprovante.refresh_from_db()
        self.assertEqual(self.comprovante.status, InboxItem.Status.MERGED)
        self.assertEqual(self.comprovante.merged_into_id, primary.pk)
        self.assertTrue(self.comprovante.attachment)
        self.assertNotEqual(
            self.comprovante.attachment.name,
            slots[1].file.name,
        )

    def test_merge_text_only_and_pdf_promotes_pdf_to_primary(self) -> None:
        text_only, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            original_text="Linha digitável 34191.79001",
            received_at=timezone.now() - timedelta(minutes=10),
            telegram_chat_id=10,
            telegram_message_id=99,
        )

        primary = merge_inbox_items([text_only.pk, self.boleto.pk])

        self.assertEqual(primary.pk, text_only.pk)
        self.assertTrue(primary.attachment)
        self.assertEqual(primary.original_filename, "boleto.pdf")
        self.assertEqual(primary.extra_attachments.count(), 0)
        self.assertIn("Linha digitável 34191.79001", primary.original_text)
        self.assertIn("Boleto internet", primary.original_text)

    def test_merge_chained_three_drafts_keeps_all_attachments(self) -> None:
        nota, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 nota"),
            attachment_name="nota.pdf",
            original_filename="nota.pdf",
            mime_type="application/pdf",
            telegram_chat_id=10,
            telegram_message_id=102,
        )

        primary = merge_inbox_items([self.boleto.pk, self.comprovante.pk])
        primary = merge_inbox_items([primary.pk, nota.pk], primary_id=primary.pk)

        slots = primary.get_attachments()
        self.assertEqual([s.filename for s in slots], ["boleto.pdf", "comprovante.pdf", "nota.pdf"])
        nota.refresh_from_db()
        self.assertEqual(nota.status, InboxItem.Status.MERGED)
        self.assertEqual(nota.merged_into_id, primary.pk)

    def test_merge_preserves_telegram_deduplication_for_secondary(self) -> None:
        merge_inbox_items([self.boleto.pk, self.comprovante.pk])

        existing, created = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            telegram_chat_id=10,
            telegram_message_id=101,
        )
        self.assertFalse(created)
        self.assertEqual(existing.pk, self.comprovante.pk)

    def test_merge_validation_errors(self) -> None:
        with self.assertRaises(InboxMergeError):
            merge_inbox_items([self.boleto.pk])

        with self.assertRaises(InboxMergeError):
            merge_inbox_items([self.boleto.pk, self.boleto.pk])

        with self.assertRaises(InboxMergeError):
            merge_inbox_items([self.boleto.pk, 999999])

        discard_inbox_item(self.comprovante)
        with self.assertRaises(InboxMergeError):
            merge_inbox_items([self.boleto.pk, self.comprovante.pk])


class InboxMultiAttachmentAITests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Internet")
        self.cost_center = CostCenter.objects.create(description="Casa")
        self.boleto, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 boleto"),
            attachment_name="boleto_vivo.pdf",
            original_filename="boleto_vivo.pdf",
            mime_type="application/pdf",
            original_text="Boleto mensal",
            telegram_chat_id=20,
            telegram_message_id=200,
        )
        self.comprovante, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"\x89PNG\r\n\x1a\n recibo"),
            attachment_name="comprovante.png",
            original_filename="comprovante.png",
            mime_type="image/png",
            original_text="Pago via app",
            telegram_chat_id=20,
            telegram_message_id=201,
        )
        self.primary = merge_inbox_items([self.boleto.pk, self.comprovante.pk])

    def test_analyze_sends_all_attachments_and_applies_roles(self) -> None:
        provider = _FakeProvider(
            payload=_payload(
                description="Internet Vivo",
                amount=149.90,
                payment_method=Entry.PaymentMethod.BOLETO,
                category_id=self.category.pk,
                cost_center_id=self.cost_center.pk,
                attachment_roles=[
                    {"index": 0, "role": "fatura"},
                    {"index": 1, "role": "comprovante"},
                    {"index": 99, "role": "fatura"},
                    {"index": 0, "role": "invalido"},
                ],
            )
        )

        inbox_ai.process_inbox_item(self.primary.pk, force=True, provider=provider)

        self.assertEqual(len(provider.calls), 1)
        call = provider.calls[0]
        self.assertEqual(len(call["attachments"]), 2)
        self.assertEqual(call["attachments"][0].filename, "boleto_vivo.pdf")
        self.assertEqual(call["attachments"][1].filename, "comprovante.png")
        self.assertIn("Anexo 0: boleto_vivo.pdf", call["prompt"])
        self.assertIn("Anexo 1: comprovante.png", call["prompt"])
        self.assertIn("MESMA transação financeira", call["prompt"])

        self.primary.refresh_from_db()
        self.assertEqual(self.primary.ai_status, InboxItem.AIStatus.PROCESSED)
        self.assertEqual(self.primary.description, "Internet Vivo")
        self.assertEqual(self.primary.attachment_role, InboxItem.AttachmentRole.FATURA)
        extra = self.primary.extra_attachments.get()
        self.assertEqual(extra.role, InboxItem.AttachmentRole.COMPROVANTE)

    def test_process_ignores_merged_secondary_item(self) -> None:
        provider = _FakeProvider(payload=_payload())
        inbox_ai.process_inbox_item(self.comprovante.pk, force=True, provider=provider)
        self.assertEqual(provider.calls, [])

    def test_gemini_real_sdk_accepts_schema_with_multiple_attachments(self) -> None:
        from google.genai import types

        provider = GeminiProvider("key-test")
        schema = inbox_ai.build_result_schema(
            category_ids=[self.category.pk],
            cost_center_ids=[self.cost_center.pk],
        )
        body = {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "amount": 149.9,
                                        "attachment_roles": [
                                            {"index": 0, "role": "fatura"},
                                            {"index": 1, "role": "comprovante"},
                                        ],
                                    }
                                )
                            }
                        ],
                    }
                }
            ]
        }
        with patch.object(
            provider.client._api_client,
            "request",
            return_value=types.HttpResponse(headers={}, body=json.dumps(body)),
        ) as request:
            payload = provider.generate_json(
                prompt="Combine os dois anexos.",
                attachments=[
                    AIAttachment(
                        data=b"%PDF-1.4 boleto",
                        mime_type="application/pdf",
                        filename="boleto.pdf",
                    ),
                    AIAttachment(
                        data=b"img",
                        mime_type="image/png",
                        filename="comprovante.png",
                    ),
                ],
                schema=schema,
            )

        self.assertEqual(len(payload["attachment_roles"]), 2)
        sent = request.call_args.args[2]
        self.assertEqual(sent["generationConfig"]["responseJsonSchema"], schema)
        parts = sent["contents"][0]["parts"]
        self.assertEqual(len(parts), 3)  # 2 anexos + prompt
        self.assertIn("inlineData", parts[0])
        self.assertIn("inlineData", parts[1])


class InboxMergedImportAndLinkTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Moradia")
        self.item = InboxItem.objects.create(
            description="Condomínio",
            amount=Decimal("500.00"),
            transaction_date=date(2026, 10, 5),
            transaction_type=InboxItem.TransactionType.EXPENSE,
            payment_method=Entry.PaymentMethod.BOLETO,
            category=self.category,
            attachment_role=InboxItem.AttachmentRole.FATURA,
            original_filename="boleto_condominio.pdf",
            mime_type="application/pdf",
        )
        self.item.attachment.save(
            "boleto_condominio.pdf", ContentFile(b"%PDF-1.4 boleto"), save=True
        )
        self.extra = InboxAttachment(
            inbox_item=self.item,
            original_filename="comprovante_condominio.pdf",
            mime_type="application/pdf",
            role=InboxItem.AttachmentRole.COMPROVANTE,
        )
        self.extra.file.save(
            "comprovante_condominio.pdf",
            ContentFile(b"%PDF-1.4 comprovante"),
            save=True,
        )

    def _entry_form_data(self) -> dict:
        return {
            "description": "Condomínio",
            "category": self.category.pk,
            "cost_center": "",
            "forma_pagamento": Entry.PaymentMethod.BOLETO,
            "due_date": "2026-10-05",
            "tipo_lancamento": EntryForm.PAY,
            "original_value": "500.00",
            "received_value": "500.00",
            "payment_date": "2026-10-05",
        }

    def test_import_uses_ai_suggested_fatura_and_comprovante_roles(self) -> None:
        fatura_slot, comp_slot = default_entry_attachment_slots(self.item)
        self.assertEqual(fatura_slot, "primary")
        self.assertEqual(comp_slot, f"extra:{self.extra.pk}")

        entry = import_inbox_item(self.item, form=EntryForm(self._entry_form_data()))

        self.assertTrue(entry.fatura)
        self.assertTrue(entry.comprovante)
        with entry.fatura.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 boleto")
        with entry.comprovante.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 comprovante")

    def test_import_allows_manual_slot_override_and_none(self) -> None:
        entry = import_inbox_item(
            self.item,
            form=EntryForm(self._entry_form_data()),
            fatura_slot=f"extra:{self.extra.pk}",
            comprovante_slot="",
        )
        self.assertTrue(entry.fatura)
        self.assertFalse(entry.comprovante)
        with entry.fatura.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 comprovante")

    def test_import_rejects_same_slot_for_both_fields(self) -> None:
        with self.assertRaises(InboxValidationError) as ctx:
            import_inbox_item(
                self.item,
                form=EntryForm(self._entry_form_data()),
                fatura_slot="primary",
                comprovante_slot="primary",
            )
        self.assertIn(
            "Escolha arquivos diferentes",
            " ".join(ctx.exception.form.non_field_errors()),
        )
        self.assertEqual(Entry.objects.count(), 0)

    def test_link_copies_both_attachments_without_overwriting_existing(self) -> None:
        open_entry = Entry.objects.create(
            description="Condomínio previsto",
            category=self.category,
            forma_pagamento=Entry.PaymentMethod.BOLETO,
            due_date=date(2026, 10, 5),
            original_value=Decimal("-500.00"),
        )
        open_entry.fatura.save(
            "fatura_antiga.pdf", ContentFile(b"%PDF-1.4 antiga"), save=True
        )

        form = InboxLinkEntryForm(
            data={
                "entry": open_entry.pk,
                "payment_date": "2026-10-05",
                "received_value": "500.00",
            },
            queryset=open_entries_for_link(),
        )
        linked = link_inbox_item_to_entry(self.item, form=form)

        # Fatura pré-existente é mantida; comprovante é preenchido com o slot da Inbox.
        with linked.fatura.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 antiga")
        with linked.comprovante.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 comprovante")

    def test_merged_item_cannot_be_imported_linked_or_discarded(self) -> None:
        other = InboxItem.objects.create(description="Outro")
        merge_inbox_items([other.pk, self.item.pk], primary_id=other.pk)
        self.item.refresh_from_db()

        with self.assertRaises(InboxAlreadyMergedError):
            import_inbox_item(self.item, form=EntryForm(self._entry_form_data()))

        with self.assertRaises(InboxAlreadyMergedError):
            discard_inbox_item(self.item)


@override_settings(INBOX_TASKS_EAGER=True)
class InboxMergeViewTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="maria", password="segredo123"
        )
        self.client.force_login(self.user)
        config = AppSettings.load()
        config.task_mode = AppSettings.TaskMode.EAGER
        config.save()

        self.category = Category.objects.create(description="Utilidades")
        now = timezone.now()
        self.draft1, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 boleto"),
            attachment_name="boleto.pdf",
            original_filename="boleto.pdf",
            mime_type="application/pdf",
            received_at=now - timedelta(minutes=2),
            description="Boleto energia",
        )
        self.draft2, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"%PDF-1.4 comprovante"),
            attachment_name="comprovante.pdf",
            original_filename="comprovante.pdf",
            mime_type="application/pdf",
            received_at=now,
            description="Comprovante energia",
        )

    def test_list_renders_merge_controls(self) -> None:
        response = self.client.get(reverse("entries:inbox_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Juntar e analisar com IA")
        self.assertContains(response, 'name="item_ids"')

    def test_merge_from_list_merges_and_runs_ai(self) -> None:
        fake_provider = _FakeProvider(
            payload=_payload(
                description="Conta de luz",
                amount=210.50,
                payment_method=Entry.PaymentMethod.BOLETO,
                category_id=self.category.pk,
                attachment_roles=[
                    {"index": 0, "role": "fatura"},
                    {"index": 1, "role": "comprovante"},
                ],
            )
        )
        with patch.object(inbox_ai, "build_active_provider", return_value=fake_provider):
            response = self.client.post(
                reverse("entries:inbox_merge"),
                data={"item_ids": [str(self.draft1.pk), str(self.draft2.pk)]},
            )

        self.assertRedirects(
            response, reverse("entries:inbox_detail", args=[self.draft1.pk])
        )
        self.draft1.refresh_from_db()
        self.draft2.refresh_from_db()
        self.assertEqual(self.draft1.description, "Conta de luz")
        self.assertEqual(self.draft1.ai_status, InboxItem.AIStatus.PROCESSED)
        self.assertEqual(self.draft1.total_attachments_count, 2)
        self.assertEqual(self.draft2.status, InboxItem.Status.MERGED)
        self.assertEqual(self.draft2.merged_into_id, self.draft1.pk)

        # Detalhe exibe ambos os anexos e seletores pré-preenchidos.
        detail = self.client.get(reverse("entries:inbox_detail", args=[self.draft1.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Anexos (2)")
        self.assertContains(detail, "boleto.pdf")
        self.assertContains(detail, "comprovante.pdf")
        self.assertContains(detail, 'name="inbox_fatura_slot"')
        self.assertContains(detail, 'name="inbox_comprovante_slot"')

        # Detalhe do secundário mostra aviso de mesclado e oculta ações.
        merged_detail = self.client.get(
            reverse("entries:inbox_detail", args=[self.draft2.pk])
        )
        self.assertEqual(merged_detail.status_code, 200)
        self.assertContains(merged_detail, "Este rascunho foi mesclado")
        self.assertNotContains(merged_detail, "Importar lançamento</button>")

        # Lista em "Todos" mostra badge Mesclado; "Pendentes" oculta o secundário.
        pending_list = self.client.get(reverse("entries:inbox_list"))
        self.assertContains(pending_list, "2 arquivos")
        self.assertNotContains(pending_list, "Comprovante energia")
        all_list = self.client.get(reverse("entries:inbox_list") + "?filter=all")
        self.assertContains(all_list, "Mesclado")

    def test_merge_from_detail_respects_primary_id(self) -> None:
        fake_provider = _FakeProvider(payload=_payload(description="Combinado"))
        with patch.object(inbox_ai, "build_active_provider", return_value=fake_provider):
            response = self.client.post(
                reverse("entries:inbox_merge"),
                data={"primary_id": str(self.draft2.pk), "item_ids": [str(self.draft1.pk)]},
            )
        self.assertRedirects(
            response, reverse("entries:inbox_detail", args=[self.draft2.pk])
        )
        self.draft1.refresh_from_db()
        self.assertEqual(self.draft1.status, InboxItem.Status.MERGED)
        self.assertEqual(self.draft1.merged_into_id, self.draft2.pk)

    def test_merge_with_single_item_redirects_with_warning(self) -> None:
        response = self.client.post(
            reverse("entries:inbox_merge"),
            data={"item_ids": [str(self.draft1.pk)]},
            follow=True,
        )
        self.assertRedirects(response, reverse("entries:inbox_list"))
        self.assertContains(response, "Selecione pelo menos dois rascunhos")

    def test_import_view_respects_selected_slots(self) -> None:
        merge_inbox_items([self.draft1.pk, self.draft2.pk])
        extra = self.draft1.extra_attachments.get()

        response = self.client.post(
            reverse("entries:inbox_import", args=[self.draft1.pk]),
            data={
                "description": "Conta de luz",
                "category": self.category.pk,
                "cost_center": "",
                "forma_pagamento": Entry.PaymentMethod.BOLETO,
                "due_date": "2026-10-05",
                "tipo_lancamento": EntryForm.PAY,
                "original_value": "210.50",
                "received_value": "210.50",
                "payment_date": "2026-10-05",
                "inbox_fatura_slot": "primary",
                "inbox_comprovante_slot": f"extra:{extra.pk}",
            },
        )
        self.assertRedirects(response, reverse("entries:inbox_list"))
        entry = Entry.objects.get()
        with entry.fatura.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 boleto")
        with entry.comprovante.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 comprovante")

    def test_import_view_rejects_duplicate_slot_selection(self) -> None:
        merge_inbox_items([self.draft1.pk, self.draft2.pk])

        response = self.client.post(
            reverse("entries:inbox_import", args=[self.draft1.pk]),
            data={
                "description": "Conta de luz",
                "category": self.category.pk,
                "cost_center": "",
                "forma_pagamento": Entry.PaymentMethod.BOLETO,
                "due_date": "2026-10-05",
                "tipo_lancamento": EntryForm.PAY,
                "original_value": "210.50",
                "inbox_fatura_slot": "primary",
                "inbox_comprovante_slot": "primary",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Escolha arquivos diferentes", status_code=400)
        self.assertEqual(Entry.objects.count(), 0)
