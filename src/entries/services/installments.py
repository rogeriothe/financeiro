"""Cálculo de datas e valores de lançamentos repetidos."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

CENT = Decimal("0.01")


def add_months(start: date, months: int) -> date:
    """Soma meses mantendo o dia; em mês mais curto, usa o último dia."""
    index = start.year * 12 + (start.month - 1) + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def installment_dates(
    start: date, count: int, *, months: int = 0, days: int = 0
) -> list[date]:
    """Datas calculadas sempre a partir da primeira, para 31/01 não virar dia 28."""
    return [
        add_months(start, months * index) + timedelta(days=days * index)
        for index in range(count)
    ]


def split_total(total: Decimal, count: int) -> list[Decimal]:
    """Divide o total em parcelas; os centavos que sobram ficam na primeira."""
    sign = -1 if total < 0 else 1
    cents = int(abs(total) / CENT)
    base, remainder = divmod(cents, count)
    values = [base * CENT * sign] * count
    values[0] += remainder * CENT * sign
    return values
