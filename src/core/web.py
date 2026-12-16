"""Utilitários compartilhados pelas views (querystring, retorno, formulários)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import urlencode

from django.core.paginator import Page
from django.forms import BaseForm
from django.http import HttpRequest
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme


def build_querystring(**params: Any) -> str:
    return urlencode({k: v for k, v in params.items() if v not in ("", None)})


def parse_int(value: Any) -> int | None:
    """Inteiro positivo que cabe em uma chave primária, ou None."""
    text = str(value or "").strip()
    if not text.isascii() or not text.isdigit() or len(text) > 18:
        return None
    return int(text)


def safe_return_to(request: HttpRequest, fallback: str) -> str:
    """Caminho interno informado em ``return_to``; ignora URLs externas."""
    target = request.POST.get("return_to", "").strip()
    if target.startswith("/") and url_has_allowed_host_and_scheme(
        target, allowed_hosts=None
    ):
        return target
    return fallback


def percentage(part: Decimal, total: Decimal) -> int:
    """Percentual inteiro limitado a 100."""
    if total <= 0:
        return 0
    value = (part / total * 100).quantize(Decimal("1"), ROUND_HALF_UP)
    return min(100, int(value))


def form_values(form: BaseForm) -> dict[str, str]:
    """Valores do formulário já no formato esperado pelos inputs HTML."""

    def _format(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, Decimal):
            return f"{value:.2f}"
        if isinstance(value, datetime):
            if timezone.is_aware(value):
                value = timezone.localtime(value)
            return value.strftime("%Y-%m-%dT%H:%M")
        if isinstance(value, date):
            return value.isoformat()
        return str(getattr(value, "pk", value))

    return {field.name: _format(field.value()) for field in form}


def pagination_links(page: Page, **params: Any) -> dict[str, Any]:
    """Querystrings de navegação, com uma janela de 3 páginas para cada lado."""

    def link(number: int) -> str:
        return build_querystring(**params, page=number)

    last = page.paginator.num_pages
    window = range(max(1, page.number - 3), min(last, page.number + 3) + 1)
    return {
        "first": link(1),
        "previous": link(page.previous_page_number() if page.has_previous() else 1),
        "next": link(page.next_page_number() if page.has_next() else last),
        "last": link(last),
        "pages": [{"number": number, "link": link(number)} for number in window],
    }
