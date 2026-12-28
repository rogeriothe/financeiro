"""Categoria e centro de custo usados quando nenhum é localizado."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Category
    from entries.models import CostCenter

FALLBACK_LABEL = "-- definir depois --"


def fallback_category() -> Category:
    from core.models import Category

    category, _ = Category.objects.get_or_create(description=FALLBACK_LABEL)
    return category


def fallback_cost_center() -> CostCenter:
    from entries.models import CostCenter

    cost_center, _ = CostCenter.objects.get_or_create(description=FALLBACK_LABEL)
    return cost_center
