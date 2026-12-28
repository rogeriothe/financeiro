from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from core.defaults import fallback_category, fallback_cost_center
from core.models import Category


class EntryQuerySet(models.QuerySet):
    def receivables(self) -> models.QuerySet[Entry]:
        return self.filter(original_value__gt=0)

    def payables(self) -> models.QuerySet[Entry]:
        return self.filter(original_value__lt=0)

    def open(self) -> models.QuerySet[Entry]:
        return self.filter(payment_date__isnull=True)

    def settled(self) -> models.QuerySet[Entry]:
        return self.filter(payment_date__isnull=False)


class CostCenter(models.Model):
    description = models.CharField("Descrição", max_length=255, unique=True)

    class Meta:
        ordering = ["description"]
        verbose_name = "centro de custo"
        verbose_name_plural = "centros de custo"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return self.description


class Entry(models.Model):
    class PaymentMethod(models.TextChoices):
        PIX = "PIX", "PIX"
        CASH = "Espécie", "Espécie"
        CREDIT = "Crédito", "Crédito"
        DEBIT = "Débito", "Débito"
        BOLETO = "Boleto", "Boleto"

    description = models.CharField("Descrição", max_length=255)
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="entries",
        verbose_name="Categoria",
    )
    cost_center = models.ForeignKey(
        CostCenter,
        on_delete=models.PROTECT,
        related_name="entries",
        verbose_name="Centro de custo",
        null=True,
        blank=True,
    )
    forma_pagamento = models.CharField(
        "Forma de pagamento",
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.PIX,
    )
    due_date = models.DateField("Data de vencimento")
    original_value = models.DecimalField(
        "Valor original",
        max_digits=12,
        decimal_places=2,
        help_text="Use valores positivos para recebimentos e negativos para pagamentos.",
    )
    received_value = models.DecimalField(
        "Valor recebido/pago",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Preencha quando o valor for liquidado. Use o mesmo sinal do valor original.",
    )
    payment_date = models.DateField("Data de pagamento", null=True, blank=True)
    fatura = models.FileField(
        "Fatura",
        upload_to="entries/faturas/",
        validators=[FileExtensionValidator(["pdf", "png", "jpg", "jpeg"])],
        null=True,
        blank=True,
    )
    comprovante = models.FileField(
        "Comprovante",
        upload_to="entries/comprovantes/",
        validators=[FileExtensionValidator(["pdf", "png", "jpg", "jpeg"])],
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    objects = EntryQuerySet.as_manager()

    class Meta:
        ordering = ["-due_date", "-created_at"]
        verbose_name = "lançamento"
        verbose_name_plural = "lançamentos"

    def save(self, *args, **kwargs) -> None:
        # Sem categoria ou centro de custo localizado, fica para definir depois.
        if self.category_id is None:
            self.category = fallback_category()
        if self.cost_center_id is None:
            self.cost_center = fallback_cost_center()
        super().save(*args, **kwargs)

    def __str__(self) -> str:  # pragma: no cover - human readable
        return f"{self.description} ({self.due_date:%d/%m/%Y})"

    @property
    def kind(self) -> str:
        return "Recebimento" if self.original_value >= 0 else "Pagamento"

    @property
    def status(self) -> str:
        return "Liquidado" if self.payment_date else "Em aberto"

    @property
    def original_value_abs(self) -> Decimal:
        return abs(self.original_value)

    @property
    def received_value_abs(self) -> Decimal:
        return abs(self.received_value or Decimal("0.00"))

    @property
    def outstanding_value(self) -> Decimal:
        received = self.received_value or Decimal("0.00")
        return self.original_value - received

    def mark_as_paid(self, amount: Decimal | None = None, date=None) -> None:
        """Helper to settle the launch programmatically."""
        self.received_value = amount if amount is not None else self.original_value
        self.payment_date = date or timezone.now().date()
        self.save(update_fields=["received_value", "payment_date", "updated_at"])


def inbox_attachment_path(
    instance: InboxItem | InboxAttachment, filename: str
) -> str:
    return f"inbox/{timezone.now():%Y/%m}/{filename}"


@dataclass(frozen=True)
class InboxAttachmentSlot:
    """Visão unificada dos anexos de um InboxItem (principal ou adicional)."""

    key: str
    file: Any
    filename: str
    mime_type: str
    is_image: bool
    role: str
    role_label: str
    extra_attachment: InboxAttachment | None = None

    @property
    def url(self) -> str:
        return self.file.url if self.file else ""


class InboxItem(models.Model):
    """Caixa de entrada genérica: dados capturados que ainda não viraram lançamento."""

    class Source(models.TextChoices):
        TELEGRAM = "telegram", "Telegram"
        WEB = "web", "Upload web"
        EMAIL = "email", "E-mail"
        CSV = "csv", "CSV"
        API = "api", "API"
        OTHER = "other", "Outra origem"

    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        IMPORTED = "imported", "Importado"
        DISCARDED = "discarded", "Descartado"
        MERGED = "merged", "Mesclado"

    class AttachmentRole(models.TextChoices):
        UNKNOWN = "", "Não classificado"
        FATURA = "fatura", "Fatura / Boleto"
        COMPROVANTE = "comprovante", "Comprovante"

    class AIStatus(models.TextChoices):
        NOT_PROCESSED = "not_processed", "Não processado"
        PENDING = "pending", "Na fila"
        PROCESSING = "processing", "Processando"
        PROCESSED = "processed", "Processado"
        ERROR = "error", "Erro"

    class TransactionType(models.TextChoices):
        EXPENSE = "expense", "Despesa"
        INCOME = "income", "Receita"

    source = models.CharField(
        "Origem",
        max_length=20,
        choices=Source.choices,
        default=Source.TELEGRAM,
    )
    status = models.CharField(
        "Situação",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    ai_status = models.CharField(
        "Situação da IA",
        max_length=20,
        choices=AIStatus.choices,
        default=AIStatus.NOT_PROCESSED,
    )

    external_id = models.CharField("ID externo", max_length=255, blank=True)
    telegram_user_id = models.BigIntegerField("Usuário Telegram", null=True, blank=True)
    telegram_chat_id = models.BigIntegerField("Chat Telegram", null=True, blank=True)
    telegram_message_id = models.BigIntegerField(
        "Mensagem Telegram",
        null=True,
        blank=True,
    )

    attachment = models.FileField(
        "Comprovante original",
        upload_to=inbox_attachment_path,
        validators=[FileExtensionValidator(["pdf", "png", "jpg", "jpeg", "webp"])],
        null=True,
        blank=True,
    )
    original_filename = models.CharField("Arquivo original", max_length=255, blank=True)
    mime_type = models.CharField("Tipo do arquivo", max_length=100, blank=True)
    attachment_role = models.CharField(
        "Papel do anexo",
        max_length=20,
        choices=AttachmentRole.choices,
        default=AttachmentRole.UNKNOWN,
        blank=True,
    )
    original_text = models.TextField("Texto recebido", blank=True)

    description = models.CharField("Descrição", max_length=255, blank=True)
    amount = models.DecimalField(
        "Valor",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Valor absoluto da transação; o tipo define o sinal no lançamento.",
    )
    transaction_date = models.DateField("Data da transação", null=True, blank=True)
    transaction_type = models.CharField(
        "Tipo",
        max_length=10,
        choices=TransactionType.choices,
        blank=True,
    )
    payment_method = models.CharField(
        "Forma de pagamento",
        max_length=20,
        choices=Entry.PaymentMethod.choices,
        blank=True,
    )
    recipient_name = models.CharField("Destinatário", max_length=255, blank=True)
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        related_name="inbox_items",
        verbose_name="Categoria",
        null=True,
        blank=True,
    )
    cost_center = models.ForeignKey(
        CostCenter,
        on_delete=models.SET_NULL,
        related_name="inbox_items",
        verbose_name="Centro de custo",
        null=True,
        blank=True,
    )

    ai_provider = models.CharField("Provedor de IA", max_length=50, blank=True)
    ai_model = models.CharField("Modelo de IA", max_length=100, blank=True)
    ai_confidence = models.DecimalField(
        "Confiança da IA",
        max_digits=4,
        decimal_places=3,
        null=True,
        blank=True,
    )
    ai_raw_result = models.JSONField("Resposta da IA", null=True, blank=True)
    ai_error = models.TextField("Erro da IA", blank=True)
    ai_processed_at = models.DateTimeField("IA processada em", null=True, blank=True)

    imported_entry = models.OneToOneField(
        Entry,
        on_delete=models.SET_NULL,
        related_name="inbox_item",
        verbose_name="Lançamento gerado",
        null=True,
        blank=True,
    )
    merged_into = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        related_name="merged_sources",
        verbose_name="Mesclado em",
        null=True,
        blank=True,
    )

    received_at = models.DateTimeField("Recebido em", default=timezone.now)
    imported_at = models.DateTimeField("Importado em", null=True, blank=True)
    manually_edited_at = models.DateTimeField(
        "Editado manualmente em",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        ordering = ["-received_at", "-created_at"]
        verbose_name = "item da inbox"
        verbose_name_plural = "itens da inbox"
        constraints = [
            models.UniqueConstraint(
                fields=["telegram_chat_id", "telegram_message_id"],
                condition=models.Q(
                    telegram_chat_id__isnull=False,
                    telegram_message_id__isnull=False,
                ),
                name="uniq_inbox_telegram_message",
            )
        ]
        indexes = [
            models.Index(fields=["status", "-received_at"], name="inbox_status_received_idx"),
            models.Index(fields=["source"], name="inbox_source_idx"),
            models.Index(fields=["ai_status"], name="inbox_ai_status_idx"),
        ]

    def __str__(self) -> str:  # pragma: no cover - human readable
        label = self.description or self.original_filename or "sem descrição"
        return f"Inbox #{self.pk} - {label}"

    @property
    def is_pending(self) -> bool:
        return self.status == self.Status.PENDING

    @property
    def is_imported(self) -> bool:
        return self.status == self.Status.IMPORTED or self.imported_entry_id is not None

    @property
    def is_merged(self) -> bool:
        return self.status == self.Status.MERGED or self.merged_into_id is not None

    @property
    def is_locked(self) -> bool:
        return self.is_imported or self.is_merged

    @property
    def is_manually_edited(self) -> bool:
        return self.manually_edited_at is not None

    @property
    def attachment_is_image(self) -> bool:
        if self.mime_type:
            return self.mime_type.startswith("image/")
        return bool(self.attachment) and not self.attachment.name.lower().endswith(".pdf")

    def get_attachments(self) -> list[InboxAttachmentSlot]:
        """Devolve todos os anexos (principal + adicionais) em ordem determinística."""
        slots: list[InboxAttachmentSlot] = []
        if self.attachment:
            filename = (
                self.original_filename or self.attachment.name.rsplit("/", 1)[-1]
            )
            slots.append(
                InboxAttachmentSlot(
                    key="primary",
                    file=self.attachment,
                    filename=filename,
                    mime_type=self.mime_type,
                    is_image=self.attachment_is_image,
                    role=self.attachment_role,
                    role_label=self.get_attachment_role_display(),
                )
            )
        if self.pk:
            for extra in self.extra_attachments.all():
                if not extra.file:
                    continue
                filename = extra.original_filename or extra.file.name.rsplit("/", 1)[-1]
                slots.append(
                    InboxAttachmentSlot(
                        key=f"extra:{extra.pk}",
                        file=extra.file,
                        filename=filename,
                        mime_type=extra.mime_type,
                        is_image=extra.is_image,
                        role=extra.role,
                        role_label=extra.get_role_display(),
                        extra_attachment=extra,
                    )
                )
        return slots

    @property
    def total_attachments_count(self) -> int:
        count = 1 if self.attachment else 0
        if self.pk:
            count += len(self.extra_attachments.all())
        return count

    @property
    def signed_amount(self) -> Decimal | None:
        """Valor com o sinal usado pelo Entry (negativo para despesas)."""
        if self.amount is None:
            return None
        amount = abs(self.amount)
        return -amount if self.transaction_type != self.TransactionType.INCOME else amount


class InboxAttachment(models.Model):
    """Anexos adicionais incorporados a um InboxItem (ex.: ao juntar rascunhos)."""

    inbox_item = models.ForeignKey(
        InboxItem,
        on_delete=models.CASCADE,
        related_name="extra_attachments",
        verbose_name="Item da Inbox",
    )
    file = models.FileField(
        "Arquivo",
        upload_to=inbox_attachment_path,
        validators=[FileExtensionValidator(["pdf", "png", "jpg", "jpeg", "webp"])],
    )
    original_filename = models.CharField("Arquivo original", max_length=255, blank=True)
    mime_type = models.CharField("Tipo do arquivo", max_length=100, blank=True)
    role = models.CharField(
        "Papel do anexo",
        max_length=20,
        choices=InboxItem.AttachmentRole.choices,
        default=InboxItem.AttachmentRole.UNKNOWN,
        blank=True,
    )
    source_inbox_item = models.ForeignKey(
        InboxItem,
        on_delete=models.SET_NULL,
        related_name="merged_attachments",
        verbose_name="Item de origem",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = "anexo da inbox"
        verbose_name_plural = "anexos da inbox"

    def __str__(self) -> str:  # pragma: no cover - human readable
        name = self.original_filename or (self.file.name if self.file else "anexo")
        return f"Anexo #{self.pk} ({name})"

    @property
    def is_image(self) -> bool:
        if self.mime_type:
            return self.mime_type.startswith("image/")
        return bool(self.file) and not self.file.name.lower().endswith(".pdf")
