from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.test import TestCase, override_settings

from entries.bot import handlers as bot_handlers
from entries.bot import inbox as bot_inbox
from entries.models import InboxItem
from entries.tests.utils import TempMediaMixin

ALLOWED_USER_ID = 4242
BLOCKED_USER_ID = 999


def _make_update(
    *,
    user_id: int = ALLOWED_USER_ID,
    message_id: int = 1,
    chat_id: int = 77,
    photo: bool = False,
    document: SimpleNamespace | None = None,
    text: str = "",
    caption: str = "",
) -> SimpleNamespace:
    message = SimpleNamespace(
        message_id=message_id,
        chat_id=chat_id,
        date=datetime(2026, 9, 8, 12, 0, tzinfo=UTC),
        photo=[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="big")] if photo else [],
        document=document,
        text=text,
        caption=caption,
        reply_text=AsyncMock(),
    )
    return SimpleNamespace(message=message, effective_user=SimpleNamespace(id=user_id))


def _make_context() -> SimpleNamespace:
    telegram_file = SimpleNamespace(download_as_bytearray=AsyncMock(return_value=bytearray(b"conteudo")))
    return SimpleNamespace(bot=SimpleNamespace(get_file=AsyncMock(return_value=telegram_file)))


@override_settings(INBOX_TASKS_EAGER=False)
class InboxTelegramHandlerTests(TempMediaMixin, TestCase):
    def setUp(self) -> None:
        self.photo_handler, self.document_handler, self.text_handler = (
            bot_inbox.build_inbox_handlers(lambda user_id: user_id == ALLOWED_USER_ID)
        )
        patcher = patch.object(bot_inbox, "_schedule_analysis")
        self.schedule_mock = patcher.start()
        self.addCleanup(patcher.stop)

    def test_authorized_user_photo_creates_inbox_item(self) -> None:
        update = _make_update(photo=True, caption="PIX padaria")
        async_to_sync(self.photo_handler)(update, _make_context())

        item = InboxItem.objects.get()
        self.assertEqual(item.source, InboxItem.Source.TELEGRAM)
        self.assertEqual(item.telegram_user_id, ALLOWED_USER_ID)
        self.assertEqual(item.telegram_message_id, 1)
        self.assertEqual(item.mime_type, "image/jpeg")
        self.assertEqual(item.original_text, "PIX padaria")
        self.assertEqual(item.status, InboxItem.Status.PENDING)
        self.assertTrue(item.attachment)
        update.message.reply_text.assert_awaited_with(bot_inbox.RECEIVED_MESSAGE)
        self.schedule_mock.assert_called_once_with(item.pk)

    def test_authorized_user_document_creates_inbox_item(self) -> None:
        document = SimpleNamespace(
            file_id="doc-1",
            file_name="comprovante.pdf",
            mime_type="application/pdf",
            file_size=1024,
        )
        update = _make_update(document=document, message_id=2)
        async_to_sync(self.document_handler)(update, _make_context())

        item = InboxItem.objects.get()
        self.assertEqual(item.original_filename, "comprovante.pdf")
        self.assertEqual(item.mime_type, "application/pdf")
        update.message.reply_text.assert_awaited_with(bot_inbox.RECEIVED_MESSAGE)

    def test_unsupported_document_is_rejected(self) -> None:
        document = SimpleNamespace(
            file_id="doc-2",
            file_name="planilha.xlsx",
            mime_type="application/vnd.ms-excel",
            file_size=1024,
        )
        update = _make_update(document=document, message_id=3)
        async_to_sync(self.document_handler)(update, _make_context())

        self.assertEqual(InboxItem.objects.count(), 0)
        update.message.reply_text.assert_awaited_with(bot_inbox.UNSUPPORTED_MESSAGE)

    def test_unauthorized_user_cannot_create_item(self) -> None:
        update = _make_update(user_id=BLOCKED_USER_ID, photo=True)
        async_to_sync(self.photo_handler)(update, _make_context())

        self.assertEqual(InboxItem.objects.count(), 0)
        update.message.reply_text.assert_awaited_with(bot_inbox.UNAUTHORIZED_MESSAGE)

    def test_duplicated_message_does_not_create_second_item(self) -> None:
        first = _make_update(photo=True, message_id=10)
        second = _make_update(photo=True, message_id=10)
        async_to_sync(self.photo_handler)(first, _make_context())
        async_to_sync(self.photo_handler)(second, _make_context())

        self.assertEqual(InboxItem.objects.count(), 1)
        second.message.reply_text.assert_awaited_with(bot_inbox.DUPLICATED_MESSAGE)

    def test_inbox_text_command_creates_item(self) -> None:
        update = _make_update(text="/inbox PIX de R$ 35,90 para Padaria", message_id=11)
        async_to_sync(self.text_handler)(update, _make_context())

        item = InboxItem.objects.get()
        self.assertEqual(item.original_text, "PIX de R$ 35,90 para Padaria")
        self.assertFalse(item.attachment)

    def test_inbox_text_command_without_text_shows_usage(self) -> None:
        update = _make_update(text="/inbox", message_id=12)
        async_to_sync(self.text_handler)(update, _make_context())

        self.assertEqual(InboxItem.objects.count(), 0)
        update.message.reply_text.assert_awaited_with(bot_inbox.TEXT_USAGE_MESSAGE)

    def test_download_failure_keeps_inbox_empty_and_warns_user(self) -> None:
        context = _make_context()
        context.bot.get_file = AsyncMock(side_effect=RuntimeError("timeout"))
        update = _make_update(photo=True, message_id=13)
        async_to_sync(self.photo_handler)(update, context)

        self.assertEqual(InboxItem.objects.count(), 0)
        update.message.reply_text.assert_awaited()


class AuthorizationTests(TestCase):
    def test_configured_ids_allow_only_listed_users(self) -> None:
        with patch.object(bot_handlers, "AUTHORIZED_IDS", {ALLOWED_USER_ID}):
            self.assertTrue(bot_handlers._is_authorized(ALLOWED_USER_ID))
            self.assertFalse(bot_handlers._is_authorized(BLOCKED_USER_ID))

    def test_empty_ids_block_everyone(self) -> None:
        with patch.object(bot_handlers, "AUTHORIZED_IDS", set()):
            self.assertFalse(bot_handlers._is_authorized(ALLOWED_USER_ID))
            self.assertFalse(bot_handlers._is_authorized(BLOCKED_USER_ID))

    def test_inbox_handlers_are_registered_after_conversation(self) -> None:
        with patch("telegram.ext.Application.builder") as builder:
            builder.return_value.token.return_value.build.return_value = _FakeApplication()
            application = bot_handlers.build_application("token-fake")
        registered = [type(handler).__name__ for handler in application.handlers]
        self.assertIn("MessageHandler", registered)
        self.assertGreater(
            registered.index("MessageHandler"),
            registered.index("ConversationHandler"),
        )


class _FakeApplication:
    def __init__(self) -> None:
        self.handlers: list[object] = []

    def add_handler(self, handler, group: int = 0) -> None:
        self.handlers.append(handler)
