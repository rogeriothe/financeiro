from __future__ import annotations

from decimal import Decimal

from django.db import models
from django.db.models import Count, Q, Sum

ZERO = Decimal("0.00")


class Category(models.Model):
    description = models.CharField("Descrição", max_length=100, unique=True)

    class Meta:
        ordering = ["description"]
        verbose_name = "categoria"
        verbose_name_plural = "categorias"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return self.description


class AccountQuerySet(models.QuerySet):
    def with_totals(self) -> AccountQuerySet:
        return self.annotate(
            movements_count=Count("investment_movements"),
            sum_aporte=Sum(
                "investment_movements__amount",
                filter=Q(investment_movements__kind="aporte"),
            ),
            sum_resgate=Sum(
                "investment_movements__amount",
                filter=Q(investment_movements__kind="resgate"),
            ),
        ).order_by("-is_default", "name")


class Account(models.Model):
    name = models.CharField("Nome", max_length=120, unique=True)
    bank = models.CharField("Banco", max_length=120, blank=True)
    initial_balance = models.DecimalField(
        "Saldo inicial", max_digits=12, decimal_places=2, default=ZERO
    )
    # Criada por migration ("Carteira"): pode ser renomeada, mas não excluída.
    is_default = models.BooleanField("Conta padrão", default=False, editable=False)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    objects = AccountQuerySet.as_manager()

    class Meta:
        ordering = ["-is_default", "name"]
        verbose_name = "conta"
        verbose_name_plural = "contas"
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=Q(is_default=True),
                name="uniq_default_account",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.bank})" if self.bank else self.name

    # As propriedades abaixo dependem de ``with_totals()``.
    @property
    def total_aportado(self) -> Decimal:
        return self.sum_aporte or ZERO

    @property
    def total_resgatado(self) -> Decimal:
        return self.sum_resgate or ZERO

    @property
    def balance(self) -> Decimal:
        """O aporte sai da conta para o investimento; o resgate volta."""
        return self.initial_balance - self.total_aportado + self.total_resgatado
