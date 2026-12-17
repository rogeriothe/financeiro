from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import ProtectedError, Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.models import Account
from core.web import build_querystring, pagination_links, parse_int, safe_return_to

from .forms import InvestmentMovementForm, InvestmentTypeForm
from .models import ZERO, InvestmentMovement, InvestmentType, yield_percentage

Kind = InvestmentMovement.Kind
DOUGHNUT_PALETTE = (
    "#1d4ed8",
    "#15803d",
    "#b45309",
    "#0f766e",
    "#6d28d9",
    "#be123c",
    "#0369a1",
    "#4d7c0f",
)


def _last_months(today: date, count: int = 12) -> list[date]:
    """Último dia de cada um dos ``count`` meses mais recentes."""
    current = today.year * 12 + today.month - 1
    ends = []
    for index in range(current - count + 1, current + 1):
        year, month = index // 12, index % 12 + 1
        ends.append(date(year, month, calendar.monthrange(year, month)[1]))
    return ends


def _evolution(movements, today: date) -> dict[str, list[Any]]:
    """Capital aplicado e patrimônio acumulados no fim de cada mês."""
    rows = list(movements.order_by("date").values_list("date", "kind", "amount"))
    labels, capital_data, patrimonio_data = [], [], []
    capital = rendimentos = ZERO
    position = 0
    for month_end in _last_months(today):
        while position < len(rows) and rows[position][0] <= month_end:
            _, kind, amount = rows[position]
            if kind == Kind.APORTE:
                capital += amount
            elif kind == Kind.RESGATE:
                capital -= amount
            else:
                rendimentos += amount
            position += 1
        labels.append(f"{month_end:%m/%Y}")
        capital_data.append(float(capital))
        patrimonio_data.append(float(capital + rendimentos))
    return {
        "evolution_labels": labels,
        "evolution_capital": capital_data,
        "evolution_patrimonio": patrimonio_data,
    }


def _distribution(summaries: list[InvestmentType]) -> list[dict[str, Any]]:
    positive = sorted(
        (item for item in summaries if item.saldo_atual > 0),
        key=lambda item: item.saldo_atual,
        reverse=True,
    )
    total = sum((item.saldo_atual for item in positive), ZERO)
    return [
        {
            "name": item.name,
            "saldo": item.saldo_atual,
            "pct": item.saldo_atual / total * 100,
            "color": DOUGHNUT_PALETTE[index % len(DOUGHNUT_PALETTE)],
        }
        for index, item in enumerate(positive)
    ]


def _index_context(request: HttpRequest) -> dict[str, Any]:
    today = timezone.localdate()
    summaries = list(InvestmentType.objects.with_totals())
    type_id = parse_int(request.GET.get("tipo"))
    if type_id not in {item.pk for item in summaries}:
        type_id = None
    kind = request.GET.get("operacao", "all")
    kind = kind if kind in Kind.values else "all"
    search_query = request.GET.get("q", "").strip()

    scoped = [item for item in summaries if type_id in (None, item.pk)]
    movements = InvestmentMovement.objects.select_related("investment_type", "account")
    if type_id is not None:
        movements = movements.filter(investment_type_id=type_id)
    evolution = _evolution(movements, today)

    if kind != "all":
        movements = movements.filter(kind=kind)
    if search_query:
        matching_kinds = [
            value
            for value, label in Kind.choices
            if search_query.lower() in label.lower()
        ]
        movements = movements.filter(
            Q(investment_type__name__icontains=search_query)
            | Q(account__name__icontains=search_query)
            | Q(notes__icontains=search_query)
            | Q(kind__in=matching_kinds)
        )
    page_obj = Paginator(movements, 10).get_page(request.GET.get("page", 1))
    page_movements = list(page_obj.object_list)

    def total(attribute: str) -> Decimal:
        return sum((getattr(item, attribute) for item in scoped), ZERO)

    aportado = total("total_aportado")
    resgatado = total("total_resgatado")
    rendimentos = total("total_rendimentos")
    distribution = _distribution(summaries)

    index_url = reverse("investimentos:index")
    filters = {
        "tipo": type_id,
        "operacao": "" if kind == "all" else kind,
        "q": search_query,
    }
    current_query = build_querystring(
        **filters, page=page_obj.number if page_obj.number > 1 else ""
    )
    return {
        "today_iso": today.isoformat(),
        "current_url": f"{index_url}?{current_query}" if current_query else index_url,
        "summaries": summaries,
        "accounts": list(Account.objects.all()),  # a padrão vem primeiro
        "selected_type": "" if type_id is None else str(type_id),
        "selected_kind": kind,
        "search_query": search_query,
        "kind_links": {
            name: index_url
            + "?"
            + build_querystring(
                **{**filters, "operacao": "" if name == "all" else name}
            )
            for name in ("all", *Kind.values)
        },
        "total_aportado": aportado,
        "total_resgatado": resgatado,
        "total_capital_liquido": aportado - resgatado,
        "total_rendimentos": rendimentos,
        "saldo_total": aportado - resgatado + rendimentos,
        "rentabilidade_geral_pct": yield_percentage(rendimentos, aportado),
        "movements": page_movements,
        "total_movements_count": page_obj.paginator.count,
        "page_obj": page_obj,
        "pagination_links": pagination_links(page_obj, **filters),
        "distribution_items": distribution,
        "distribution_labels": [item["name"] for item in distribution],
        "distribution_values": [float(item["saldo"]) for item in distribution],
        "distribution_colors": [item["color"] for item in distribution],
        "types_map": {
            item.pk: {
                "id": item.pk,
                "name": item.name,
                "description": item.description,
            }
            for item in summaries
        },
        "movements_map": {
            item.pk: {
                "id": item.pk,
                "investment_type_id": item.investment_type_id,
                "account_id": item.account_id,
                "kind": item.kind,
                "date": item.date,
                "amount": float(item.amount),
                "notes": item.notes,
            }
            for item in page_movements
        },
        **evolution,
    }


def _back(request: HttpRequest) -> HttpResponse:
    return redirect(safe_return_to(request, reverse("investimentos:index")))


def _save(request: HttpRequest, form, success: str) -> HttpResponse:
    """Os formulários ficam em modais: erros voltam como mensagem."""
    if form.is_valid():
        instance = form.save()
        messages.success(request, success.format(instance))
    else:
        for errors in form.errors.values():
            messages.error(request, errors[0])
    return _back(request)


def _delete(request: HttpRequest, instance, success: str, protected: str = ""):
    try:
        instance.delete()
    except ProtectedError:
        messages.error(request, protected)
    else:
        messages.success(request, success)
    return _back(request)


@login_required
@require_GET
def index(request: HttpRequest) -> HttpResponse:
    return render(request, "investimentos/index.html", _index_context(request))


@login_required
@require_POST
def tipo_create(request: HttpRequest) -> HttpResponse:
    form = InvestmentTypeForm(request.POST)
    return _save(request, form, "Investimento '{0.name}' cadastrado com sucesso.")


@login_required
@require_POST
def tipo_edit(request: HttpRequest, pk: int) -> HttpResponse:
    instance = get_object_or_404(InvestmentType, pk=pk)
    form = InvestmentTypeForm(request.POST, instance=instance)
    return _save(request, form, "Investimento '{0.name}' atualizado.")


@login_required
@require_POST
def tipo_delete(request: HttpRequest, pk: int) -> HttpResponse:
    return _delete(
        request,
        get_object_or_404(InvestmentType, pk=pk),
        "Tipo de investimento removido.",
        "Não é possível excluir um tipo de investimento que possui "
        "movimentações registradas.",
    )


@login_required
@require_POST
def mov_create(request: HttpRequest) -> HttpResponse:
    form = InvestmentMovementForm(request.POST)
    return _save(request, form, "Movimentação registrada em '{0.investment_type}'.")


@login_required
@require_POST
def mov_edit(request: HttpRequest, pk: int) -> HttpResponse:
    instance = get_object_or_404(InvestmentMovement, pk=pk)
    form = InvestmentMovementForm(request.POST, instance=instance)
    return _save(request, form, "Movimentação atualizada.")


@login_required
@require_POST
def mov_delete(request: HttpRequest, pk: int) -> HttpResponse:
    return _delete(
        request,
        get_object_or_404(InvestmentMovement, pk=pk),
        "Movimentação removida.",
    )
