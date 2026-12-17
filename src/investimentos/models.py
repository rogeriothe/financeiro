from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum

from core.models import Account

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


class MovementKind(models.TextChoices):
    APORTE = "aporte", "Aporte"
    RESGATE = "resgate", "Resgate"
    RENDIMENTO = "rendimento", "Rendimento"


def yield_percentage(rendimentos: Decimal, aportado: Decimal) -> Decimal:
    if aportado <= 0:
        return ZERO
    return (rendimentos / aportado * 100).quantize(CENT, ROUND_HALF_UP)


class InvestmentTypeQuerySet(models.QuerySet):
    def with_totals(self) -> InvestmentTypeQuerySet:
        return self.annotate(
            **{
                f"sum_{kind}": Sum("movements__amount", filter=Q(movements__kind=kind))
                for kind in MovementKind.values
            }
        ).order_by("name")  # Meta.ordering não vale em consultas agregadas


class InvestmentType(models.Model):
    name = models.CharField("Nome", max_length=120, unique=True)
    description = models.TextField("Descrição", blank=True)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    objects = InvestmentTypeQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        verbose_name = "tipo de investimento"
        verbose_name_plural = "tipos de investimento"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return self.name

    # As propriedades abaixo dependem de ``with_totals()``.
    @property
    def total_aportado(self) -> Decimal:
        return self.sum_aporte or ZERO

    @property
    def total_resgatado(self) -> Decimal:
        return self.sum_resgate or ZERO

    @property
    def total_rendimentos(self) -> Decimal:
        return self.sum_rendimento or ZERO

    @property
    def saldo_atual(self) -> Decimal:
        return self.total_aportado - self.total_resgatado + self.total_rendimentos

    @property
    def rentabilidade_pct(self) -> Decimal:
        return yield_percentage(self.total_rendimentos, self.total_aportado)


class InvestmentMovement(models.Model):
    Kind = MovementKind

    investment_type = models.ForeignKey(
        InvestmentType,
        on_delete=models.PROTECT,
        related_name="movements",
        verbose_name="Investimento",
    )
    account = models.ForeignKey(
        Account,
        on_delete=models.PROTECT,
        related_name="investment_movements",
        verbose_name="Conta",
        null=True,
        blank=True,
        help_text="Origem do aporte ou destino do resgate; rendimentos não usam conta.",
    )
    kind = models.CharField("Operação", max_length=12, choices=MovementKind.choices)
    date = models.DateField("Data")
    amount = models.DecimalField(
        "Valor",
        max_digits=12,
        decimal_places=2,
        help_text="Positivo em aportes e resgates; rendimentos podem ser negativos.",
    )
    notes = models.TextField("Observações", blank=True)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "movimentação"
        verbose_name_plural = "movimentações"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return f"{self.get_kind_display()} · {self.investment_type}"

    def clean(self) -> None:
        super().clean()
        if self.kind == MovementKind.RENDIMENTO:
            self.account = None
        elif self.kind and self.account_id is None:
            raise ValidationError({"account": "Selecione uma conta válida."})
