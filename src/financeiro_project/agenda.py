"""Agenda mensal: página inicial com os lançamentos por data de vencimento."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from core.models import Category
from core.web import build_querystring, parse_int
from entries.models import CostCenter, Entry

MONTH_NAMES = (
    "Janeiro",
    "Fevereiro",
    "Março",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
)
# Dias com até 4 lançamentos mostram todos; acima disso, 3 e um botão "+N mais".
MAX_EVENTS = 4
VISIBLE_WHEN_OVERFLOW = 3
STATE_RANK = {"overdue": 0, "open": 1, "paid": 2}


def _state(entry: Entry, today: date) -> str:
    if entry.payment_date:
        return "paid"
    return "overdue" if entry.due_date < today else "open"


def _shift(year: int, month: int, offset: int) -> tuple[int, int]:
    index = year * 12 + month - 1 + offset
    return index // 12, index % 12 + 1


def _serialize(entry: Entry) -> dict[str, Any]:
    def described(obj) -> dict[str, str] | None:
        return {"description": obj.description} if obj else None

    return {
        "id": entry.pk,
        "description": entry.description,
        "calendar_state": entry.calendar_state,
        "original_value": float(entry.original_value),
        "original_value_abs": float(abs(entry.original_value)),
        "received_value_abs": float(abs(entry.received_value or 0)),
        "due_date": entry.due_date,
        "payment_date": entry.payment_date,
        "forma_pagamento": entry.forma_pagamento,
        "category": described(entry.category),
        "cost_center": described(entry.cost_center),
    }


def _cell(day: date, month: int, today: date, entries: list[Entry]) -> dict[str, Any]:
    overflow = len(entries) > MAX_EVENTS
    visible = entries[:VISIBLE_WHEN_OVERFLOW] if overflow else entries
    return {
        "date": day,
        "day_number": day.day,
        "in_current_month": day.month == month,
        "is_today": day == today,
        "visible_entries": visible,
        "hidden_count": len(entries) - len(visible),
        "entry_ids": ",".join(str(entry.pk) for entry in entries),
    }


def _month_metrics(entries: list[Entry]) -> dict[str, Any]:
    zero = Decimal("0.00")
    paid = [entry for entry in entries if entry.payment_date]
    pending = [entry for entry in entries if not entry.payment_date]

    def effective(entry: Entry) -> Decimal:
        if entry.payment_date and entry.received_value is not None:
            return entry.received_value
        return entry.original_value

    return {
        "paid_count": len(paid),
        "open_count": len(pending),
        "overdue_count": sum(e.calendar_state == "overdue" for e in pending),
        "total_paid_month": sum((abs(effective(e)) for e in paid), zero),
        "total_open_month": sum((abs(e.original_value) for e in pending), zero),
        "month_balance": sum((effective(e) for e in entries), zero),
    }


def _agenda_context(request: HttpRequest) -> dict[str, Any]:
    today = timezone.localdate()
    year = parse_int(request.GET.get("year"))
    month = parse_int(request.GET.get("month"))
    year = year if year and 1970 <= year <= 2100 else today.year
    month = month if month and 1 <= month <= 12 else today.month

    cost_center = parse_int(request.GET.get("cost_center"))
    status = request.GET.get("status", "all")
    status = status if status in {"paid", "open"} else "all"

    # Semanas completas de domingo a sábado, como no Google Agenda.
    weeks = calendar.Calendar(firstweekday=calendar.SUNDAY).monthdatescalendar(
        year, month
    )
    entries = Entry.objects.select_related("category", "cost_center").filter(
        due_date__range=(weeks[0][0], weeks[-1][-1])
    )
    if cost_center is not None:
        entries = entries.filter(cost_center_id=cost_center)
    if status != "all":
        entries = entries.filter(payment_date__isnull=status == "open")

    by_day: dict[date, list[Entry]] = defaultdict(list)
    month_entries = []
    for entry in entries:
        entry.calendar_state = _state(entry, today)
        by_day[entry.due_date].append(entry)
        if entry.due_date.month == month:
            month_entries.append(entry)
    for day_entries in by_day.values():
        day_entries.sort(
            key=lambda e: (STATE_RANK[e.calendar_state], -abs(e.original_value), e.pk)
        )

    home = reverse("home")

    def link(target_year: int, target_month: int, target_status: str = status) -> str:
        query = build_querystring(
            year=target_year,
            month=target_month,
            cost_center=cost_center,
            status="" if target_status == "all" else target_status,
        )
        return f"{home}?{query}"

    month_label = f"{MONTH_NAMES[month - 1]} {year}"
    return {
        "title": f"Agenda · {month_label}",
        "year": year,
        "month": month,
        "month_label": month_label,
        "weeks": [
            [_cell(day, month, today, by_day.get(day, [])) for day in week]
            for week in weeks
        ],
        "today_iso": today.isoformat(),
        "prev_url": link(*_shift(year, month, -1)),
        "next_url": link(*_shift(year, month, 1)),
        "today_url": link(today.year, today.month),
        "current_agenda_url": link(year, month),
        "status_links": {
            name: link(year, month, name) for name in ("all", "paid", "open")
        },
        "selected_cost_center": "" if cost_center is None else str(cost_center),
        "selected_status": status,
        "cost_centers": CostCenter.objects.order_by("description"),
        "categories": Category.objects.order_by("description"),
        "payment_methods": Entry.PaymentMethod.values,
        "calendar_entries": {
            entry.pk: _serialize(entry) for day in by_day.values() for entry in day
        },
        **_month_metrics(month_entries),
    }


@login_required
@require_GET
def agenda_view(request: HttpRequest) -> HttpResponse:
    return render(request, "agenda.html", _agenda_context(request))
