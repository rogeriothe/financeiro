"""Filtros de formatação usados nos templates (valores em pt-BR e JSON seguro)."""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django import template
from django.core.serializers.json import DjangoJSONEncoder
from django.utils.safestring import SafeString, mark_safe

register = template.Library()

CENT = Decimal("0.01")
_JSON_ESCAPES = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}


def _to_decimal(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0.00")
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


@register.filter
def brl(value: Any) -> str:
    """1234.5 -> 1.234,50"""
    text = f"{_to_decimal(value):,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


@register.filter
def brl_plain(value: Any) -> str:
    """1234.5 -> 1234,50"""
    return f"{_to_decimal(value):.2f}".replace(".", ",")


@register.filter
def absval(value: Any) -> Any:
    return abs(value) if value is not None else None


@register.filter
def pct(value: Any) -> int:
    """0.875 -> 88"""
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), ROUND_HALF_UP))


@register.filter
def tojson(value: Any) -> SafeString:
    """Serializa para uso dentro de <script>, sem permitir fechar a tag."""
    text = json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False)
    return mark_safe(text.translate(_JSON_ESCAPES))
