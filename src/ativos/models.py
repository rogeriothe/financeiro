from __future__ import annotations

from datetime import date

from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from entries.services.installments import add_months

from .services.fiscal import FiscalType

EXPIRING_DAYS = 30
DOCUMENT_EXTENSIONS = ["pdf", "xml", "png", "jpg", "jpeg", "webp"]


class AssetCategory(models.TextChoices):
    ELETRODOMESTICO = "eletrodomestico", "Eletrodoméstico"
    ELETRONICO = "eletronico", "Eletrônico"
    INFORMATICA = "informatica", "Informática"
    MOVEL = "movel", "Móvel"
    VEICULO = "veiculo", "Veículo"
    FERRAMENTA = "ferramenta", "Ferramenta"
    OUTRO = "outro", "Outro"


class WarrantyStatus(models.TextChoices):
    ACTIVE = "active", "Vigente"
    EXPIRING = "expiring", "Vencendo"
    EXPIRED = "expired", "Vencida"
    NONE = "none", "Sem garantia"


class Asset(models.Model):
    name = models.CharField("Nome", max_length=150)
    category = models.CharField(
        "Categoria",
        max_length=20,
        choices=AssetCategory.choices,
        default=AssetCategory.ELETRODOMESTICO,
    )
    brand = models.CharField("Marca", max_length=100, blank=True)
    model = models.CharField("Modelo", max_length=100, blank=True)
    serial_number = models.CharField("Nº de série", max_length=100, blank=True)
    store = models.CharField("Loja", max_length=150, blank=True)
    purchase_date = models.DateField("Data da compra")
    purchase_value = models.DecimalField(
        "Valor pago",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    warranty_months = models.PositiveSmallIntegerField(
        "Garantia de fábrica (meses)", default=0
    )
    # Conta a partir do fim da garantia de fábrica.
    extended_warranty_months = models.PositiveSmallIntegerField(
        "Garantia estendida (meses)", default=0
    )
    notes = models.TextField("Observações", blank=True)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        ordering = ["-purchase_date", "-pk"]
        verbose_name = "ativo"
        verbose_name_plural = "ativos"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return self.name

    @property
    def warranty_end(self) -> date | None:
        if not self.warranty_months:
            return None
        return add_months(self.purchase_date, self.warranty_months)

    @property
    def extended_warranty_end(self) -> date | None:
        if not self.extended_warranty_months:
            return None
        return add_months(
            self.purchase_date, self.warranty_months + self.extended_warranty_months
        )

    @property
    def coverage_end(self) -> date | None:
        return self.extended_warranty_end or self.warranty_end

    @property
    def in_extended_warranty(self) -> bool:
        """Já passou da garantia de fábrica, mas a estendida ainda cobre."""
        end, extended = self.warranty_end, self.extended_warranty_end
        today = timezone.localdate()
        return bool(extended) and (end is None or end < today) and extended >= today

    @property
    def days_left(self) -> int | None:
        end = self.coverage_end
        return None if end is None else (end - timezone.localdate()).days

    @property
    def warranty_status(self) -> str:
        days = self.days_left
        if days is None:
            return WarrantyStatus.NONE
        if days < 0:
            return WarrantyStatus.EXPIRED
        if days <= EXPIRING_DAYS:
            return WarrantyStatus.EXPIRING
        return WarrantyStatus.ACTIVE


class DocumentKind(models.TextChoices):
    NOTA_FISCAL = "nota_fiscal", "Nota fiscal"
    GARANTIA = "garantia", "Termo de garantia"
    MANUAL = "manual", "Manual"
    COMPROVANTE = "comprovante", "Comprovante"
    OUTRO = "outro", "Outro"


class AssetDocument(models.Model):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name="Ativo",
    )
    kind = models.CharField(
        "Tipo", max_length=20, choices=DocumentKind.choices, default=DocumentKind.OUTRO
    )
    title = models.CharField("Título", max_length=150, blank=True)
    file = models.FileField(
        "Arquivo",
        upload_to="ativos/%Y/%m/",
        validators=[FileExtensionValidator(DOCUMENT_EXTENSIONS)],
    )
    original_filename = models.CharField("Arquivo original", max_length=255, blank=True)
    # Preenchidos quando o XML é de uma nota fiscal; habilitam o PDF.
    fiscal_type = models.CharField(
        "Tipo de nota fiscal", max_length=10, choices=FiscalType.choices, blank=True
    )
    fiscal_key = models.CharField("Chave de acesso", max_length=50, blank=True)
    created_at = models.DateTimeField("Enviado em", auto_now_add=True)

    class Meta:
        ordering = ["kind", "created_at", "pk"]
        verbose_name = "documento do ativo"
        verbose_name_plural = "documentos do ativo"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return self.display_name

    @property
    def display_name(self) -> str:
        return self.title or self.original_filename or self.get_kind_display()

    @property
    def is_pdf(self) -> bool:
        return bool(self.file) and self.file.name.lower().endswith(".pdf")

    @property
    def is_xml(self) -> bool:
        return bool(self.file) and self.file.name.lower().endswith(".xml")

    @property
    def is_fiscal(self) -> bool:
        """XML de NF-e, NFC-e ou NFS-e, que pode ser visto em PDF."""
        return bool(self.fiscal_type)
