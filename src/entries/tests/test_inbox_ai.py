from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase

from core.ai import (
    AIAttachment,
    AIResponseError,
    AIUnavailableError,
    GeminiProvider,
    OpenAIProvider,
)
from core.models import Category
from entries.models import CostCenter, Entry, InboxItem
from entries.services import inbox_ai
from entries.services.inbox import create_inbox_item
from entries.tests.utils import TempMediaMixin


class _FakeProvider:
    """Provider de teste: nunca faz chamada real de rede."""

    provider_name = "openai"
    provider_label = "OpenAI"
    model_name = "gpt-4.1"

    def __init__(self, payload=None, error: Exception | None = None):
        self.payload = payload
        self.error = error
        self.calls: list[dict] = []

    def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.payload


class _FakeGeminiProvider(_FakeProvider):
    provider_name = "gemini"
    provider_label = "Gemini"
    model_name = "gemini-2.5-flash"


def _payload(**overrides):
    payload = {
        "transaction_type": "expense",
        "description": "Pagamento para Padaria Central",
        "amount": 35.90,
        "transaction_date": "2026-09-08",
        "payment_method": "PIX",
        "recipient_name": "Padaria Central",
        "category_id": None,
        "cost_center_id": None,
        "confidence": 0.92,
    }
    payload.update(overrides)
    return payload


class InboxAITests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Alimentação")
        self.cost_center = CostCenter.objects.create(description="Casa")
        self.item, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(b"\x89PNG\r\n\x1a\n fake"),
            attachment_name="comprovante.png",
            original_filename="comprovante.png",
            mime_type="image/png",
            telegram_chat_id=1,
            telegram_message_id=1,
        )

    def test_openai_valid_result_fills_suggestions(self) -> None:
        provider = _FakeProvider(payload=_payload(category_id=self.category.pk))
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.PROCESSED)
        self.assertEqual(self.item.status, InboxItem.Status.PENDING)
        self.assertEqual(self.item.description, "Pagamento para Padaria Central")
        self.assertEqual(self.item.amount, Decimal("35.90"))
        self.assertEqual(self.item.transaction_date, date(2026, 9, 8))
        self.assertEqual(self.item.transaction_type, InboxItem.TransactionType.EXPENSE)
        self.assertEqual(self.item.payment_method, Entry.PaymentMethod.PIX)
        self.assertEqual(self.item.category, self.category)
        self.assertEqual(self.item.ai_provider, "openai")
        self.assertEqual(self.item.ai_confidence, Decimal("0.920"))
        self.assertIsNotNone(self.item.ai_processed_at)
        self.assertEqual(Entry.objects.count(), 0)

    def test_gemini_valid_result_fills_suggestions(self) -> None:
        provider = _FakeGeminiProvider(payload=_payload())
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.PROCESSED)
        self.assertEqual(self.item.ai_provider, "gemini")

    def test_schema_and_attachment_are_sent_to_provider(self) -> None:
        provider = _FakeProvider(payload=_payload())
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        call = provider.calls[0]
        self.assertEqual(len(call["attachments"]), 1)
        self.assertEqual(call["attachments"][0].mime_type, "image/png")
        schema_properties = call["schema"]["properties"]
        self.assertIn(self.category.pk, schema_properties["category_id"]["enum"])
        self.assertIn(self.cost_center.pk, schema_properties["cost_center_id"]["enum"])

    def test_provider_error_keeps_item_pending(self) -> None:
        provider = _FakeProvider(error=AIUnavailableError("API OpenAI indisponivel"))
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.ERROR)
        self.assertEqual(self.item.status, InboxItem.Status.PENDING)
        self.assertIn("indisponivel", self.item.ai_error)
        self.assertTrue(self.item.attachment)

    def test_timeout_is_captured_as_ai_error(self) -> None:
        provider = _FakeProvider(error=TimeoutError("timeout"))
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.ERROR)
        self.assertEqual(self.item.status, InboxItem.Status.PENDING)

    def test_invalid_response_is_captured_as_ai_error(self) -> None:
        provider = _FakeProvider(error=AIResponseError("JSON inválido"))
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.ERROR)

    def test_unknown_ids_are_discarded(self) -> None:
        provider = _FakeProvider(payload=_payload(category_id=9999, cost_center_id=8888))
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.category.description, "-- definir depois --")
        self.assertEqual(self.item.cost_center.description, "-- definir depois --")

    def test_invalid_enum_values_are_discarded(self) -> None:
        provider = _FakeProvider(
            payload=_payload(payment_method="Bitcoin", transaction_type="refund")
        )
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.payment_method, "")
        self.assertEqual(self.item.transaction_type, "")

    def test_manually_edited_item_is_not_overwritten(self) -> None:
        self.item.description = "Descrição do usuário"
        self.item.save(update_fields=["description"])
        from entries.services.inbox import mark_manually_edited

        mark_manually_edited(self.item)

        provider = _FakeProvider(payload=_payload())
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.description, "Descrição do usuário")
        self.assertEqual(provider.calls, [])

    def test_provider_configuration_error_does_not_delete_item(self) -> None:
        with patch.object(inbox_ai, "build_active_provider", side_effect=AIUnavailableError("sem chave")):
            inbox_ai.process_inbox_item(self.item.pk)

        self.item.refresh_from_db()
        self.assertEqual(self.item.ai_status, InboxItem.AIStatus.ERROR)
        self.assertTrue(InboxItem.objects.filter(pk=self.item.pk).exists())
        self.assertTrue(self.item.attachment)

    def test_history_completes_missing_classification(self) -> None:
        for _ in range(2):
            Entry.objects.create(
                description="Posto Shell ABC",
                category=self.category,
                cost_center=self.cost_center,
                due_date=date(2026, 8, 1),
                original_value=Decimal("-100.00"),
            )
        provider = _FakeProvider(
            payload=_payload(description="Posto Shell ABC", recipient_name="Posto Shell ABC")
        )
        inbox_ai.process_inbox_item(self.item.pk, provider=provider)

        self.item.refresh_from_db()
        self.assertEqual(self.item.category, self.category)
        self.assertEqual(self.item.cost_center, self.cost_center)


class ProviderSelectionTests(TestCase):
    def test_build_provider_uses_ai_provider_env(self) -> None:
        with patch.dict(
            "os.environ",
            {"AI_PROVIDER": "openai", "OPENAI_API_KEY": "sk-test", "AI_MODEL": ""},
            clear=False,
        ):
            with patch("openai.OpenAI"):
                provider = inbox_ai.build_active_provider()
        self.assertIsInstance(provider, OpenAIProvider)
        self.assertEqual(provider.model_name, "gpt-4.1")

    def test_build_provider_supports_gemini_and_model_override(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "AI_PROVIDER": "gemini",
                "GEMINI_API_KEY": "key-test",
                "AI_MODEL": "gemini-2.5-pro",
            },
            clear=False,
        ):
            with patch("google.genai.Client"):
                provider = inbox_ai.build_active_provider()
        self.assertIsInstance(provider, GeminiProvider)
        self.assertEqual(provider.model_name, "gemini-2.5-pro")


class GeminiSchemaTests(TestCase):
    """Usa o SDK real do Gemini; só o transporte HTTP é simulado."""

    def setUp(self) -> None:
        self.provider = GeminiProvider("key-test")
        self.schema = inbox_ai.build_result_schema(
            category_ids=[1, 2], cost_center_ids=[3]
        )

    def _generate(self):
        from google.genai import types

        body = {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": '{"amount": 35.9}'}]}}
            ]
        }
        with patch.object(
            self.provider.client._api_client,
            "request",
            return_value=types.HttpResponse(headers={}, body=json.dumps(body)),
        ) as request:
            payload = self.provider.generate_json(
                prompt="Analise o comprovante.",
                attachments=[AIAttachment(data=b"img", mime_type="image/jpeg")],
                schema=self.schema,
            )
        self.assertEqual(payload, {"amount": 35.9})
        request.assert_called_once()
        return request.call_args.args[2]

    def test_inbox_schema_is_sent_with_the_attachment(self) -> None:
        sent = self._generate()
        self.assertEqual(sent["generationConfig"]["responseJsonSchema"], self.schema)
        self.assertIn("inlineData", sent["contents"][0]["parts"][0])

    def test_schema_rejected_by_sdk_falls_back_to_plain_json(self) -> None:
        original = self.provider.client.models.generate_content

        def reject_schema(**kwargs):
            if "response_json_schema" in kwargs["config"]:
                raise AttributeError("'list' object has no attribute 'upper'")
            return original(**kwargs)

        with patch.object(
            self.provider.client.models, "generate_content", side_effect=reject_schema
        ):
            with self.assertLogs("core.ai", level="WARNING"):
                sent = self._generate()
        self.assertNotIn("responseJsonSchema", sent["generationConfig"])


class HttpxLoggingTests(TestCase):
    def test_request_urls_are_not_logged(self) -> None:
        self.assertFalse(logging.getLogger("httpx").isEnabledFor(logging.INFO))
