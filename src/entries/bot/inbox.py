"""Handlers do Telegram que alimentam a Inbox.

Fluxo: salvar o comprovante -> responder imediatamente -> analisar com IA depois.
A resposta ao usuário nunca espera o provedor de IA.
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.core.files.base import ContentFile
from telegram import Update
from telegram.ext import ContextTypes

from entries.models import InboxItem
from entries.services.inbox import create_inbox_item, guess_mime_type
from entries.services.inbox_ai import process_inbox_item
from entries.tasks import run_background

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
SUPPORTED_DOCUMENT_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
}

RECEIVED_MESSAGE = "📥 Comprovante recebido e salvo na Inbox."
DUPLICATED_MESSAGE = "📥 Este comprovante já estava na Inbox."
UNAUTHORIZED_MESSAGE = "Seu usuário não está autorizado para este bot."
UNSUPPORTED_MESSAGE = (
    "Formato não suportado. Envie PDF, PNG, JPG ou WEBP."
)
TEXT_USAGE_MESSAGE = (
    "Envie o texto junto com o comando. Ex.: /inbox PIX de R$ 35,90 para Padaria Central"
)


@sync_to_async
def _create_item(**kwargs: Any) -> tuple[int, bool]:
    item, created = create_inbox_item(**kwargs)
    return item.pk, created


def _schedule_analysis(item_id: int) -> None:
    run_background(process_inbox_item, item_id)


async def _reply(update: Update, text: str) -> None:
    if update.message:
        await update.message.reply_text(text)


async def _download(context: ContextTypes.DEFAULT_TYPE, file_id: str) -> bytes:
    telegram_file = await context.bot.get_file(file_id)
    return bytes(await telegram_file.download_as_bytearray())


async def _store(
    update: Update,
    *,
    content: bytes | None,
    filename: str,
    mime_type: str,
    original_text: str,
) -> None:
    message = update.message
    user = update.effective_user
    attachment = ContentFile(content) if content is not None else None
    item_id, created = await _create_item(
        source=InboxItem.Source.TELEGRAM,
        attachment=attachment,
        attachment_name=filename,
        original_filename=filename,
        mime_type=mime_type,
        original_text=original_text,
        received_at=message.date if message else None,
        telegram_user_id=user.id if user else None,
        telegram_chat_id=message.chat_id if message else None,
        telegram_message_id=message.message_id if message else None,
    )
    if not created:
        await _reply(update, DUPLICATED_MESSAGE)
        return
    await _reply(update, RECEIVED_MESSAGE)
    _schedule_analysis(item_id)


def build_inbox_handlers(is_authorized):
    """Cria os handlers da Inbox reaproveitando a checagem de autorização do bot."""

    async def _guard(update: Update) -> bool:
        user = update.effective_user
        if user and is_authorized(user.id):
            return True
        logger.warning(
            "Inbox: acesso negado ao usuário Telegram %s.",
            user.id if user else "desconhecido",
        )
        await _reply(update, UNAUTHORIZED_MESSAGE)
        return False

    async def receive_inbox_photo(
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not await _guard(update):
            return
        message = update.message
        if not message or not message.photo:
            return
        photo = message.photo[-1]
        try:
            content = await _download(context, photo.file_id)
        except Exception:  # noqa: BLE001 - falha de rede/Telegram
            logger.exception("Inbox: falha ao baixar foto do Telegram.")
            await _reply(update, "Não consegui baixar a imagem. Tente enviar novamente.")
            return
        await _store(
            update,
            content=content,
            filename=f"telegram_{message.message_id}.jpg",
            mime_type="image/jpeg",
            original_text=message.caption or "",
        )

    async def receive_inbox_document(
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not await _guard(update):
            return
        message = update.message
        if not message or not message.document:
            return
        document = message.document
        mime_type = document.mime_type or guess_mime_type(document.file_name or "")
        if mime_type not in SUPPORTED_DOCUMENT_MIME_TYPES:
            await _reply(update, UNSUPPORTED_MESSAGE)
            return
        if document.file_size and document.file_size > MAX_ATTACHMENT_BYTES:
            await _reply(update, "Arquivo muito grande (limite de 20 MB).")
            return
        try:
            content = await _download(context, document.file_id)
        except Exception:  # noqa: BLE001 - falha de rede/Telegram
            logger.exception("Inbox: falha ao baixar documento do Telegram.")
            await _reply(update, "Não consegui baixar o arquivo. Tente enviar novamente.")
            return
        await _store(
            update,
            content=content,
            filename=document.file_name or f"telegram_{message.message_id}",
            mime_type=mime_type,
            original_text=message.caption or "",
        )

    async def receive_inbox_text(
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        del context
        if not await _guard(update):
            return
        message = update.message
        if not message:
            return
        text = " ".join((message.text or "").split(" ")[1:]).strip()
        if not text:
            await _reply(update, TEXT_USAGE_MESSAGE)
            return
        await _store(
            update,
            content=None,
            filename="",
            mime_type="",
            original_text=text,
        )

    return receive_inbox_photo, receive_inbox_document, receive_inbox_text
