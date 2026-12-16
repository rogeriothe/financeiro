from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Case, Count, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Abs
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.models import Category
from core.web import (
    build_querystring,
    form_values,
    pagination_links,
    parse_int,
    percentage,
    safe_return_to,
)

from .forms import EntryCreateForm, EntryForm, QuickEntryForm
from .models import CostCenter, Entry, EntryQuerySet
from .services.report import build_entries_report

STATUS_FILTERS = ("all", "open", "overdue", "paid")
STATUS_LABELS = {"open": "Em aberto", "overdue": "Vencidos", "paid": "Liquidados"}
KIND_LABELS = {"receber": "Receber", "pagar": "Pagar"}
MONTH_LABELS = (
    "Jan",
    "Fev",
    "Mar",
    "Abr",
    "Mai",
    "Jun",
    "Jul",
    "Ago",
    "Set",
    "Out",
    "Nov",
    "Dez",
)
DEFAULT_SORT_BY = "due_date"
DEFAULT_SORT_DIRECTION = "asc"
SORTABLE_COLUMNS = {
    "description",
    "category",
    "cost_center",
    "kind",
    "original_value",
    "received_value",
    "due_date",
    "payment_date",
    "status",
}


def _normalize_sort(request: HttpRequest | None) -> tuple[str, str]:
    if not request:
        return DEFAULT_SORT_BY, DEFAULT_SORT_DIRECTION
    sort_by = request.GET.get("sort", DEFAULT_SORT_BY)
    sort_direction = request.GET.get("dir", DEFAULT_SORT_DIRECTION)
    if sort_by not in SORTABLE_COLUMNS:
        sort_by = DEFAULT_SORT_BY
    if sort_direction not in {"asc", "desc"}:
        sort_direction = DEFAULT_SORT_DIRECTION
    return sort_by, sort_direction


def _column_order(sort_by: str, sort_direction: str) -> tuple[list[Any], bool]:
    descending = sort_direction == "desc"
    if sort_by == "payment_date":
        return [F("payment_date").desc(nulls_last=True) if descending else F("payment_date").asc(nulls_last=True)], descending
    if sort_by in {"original_value", "received_value"}:
        # A tabela mostra os valores sem sinal; ordena pelo que aparece.
        value = Abs(sort_by)
        return [value.desc(nulls_last=True) if descending else value.asc(nulls_last=True)], descending
    if sort_by == "cost_center":
        return [
            F("cost_center__description").desc(nulls_last=True)
            if descending
            else F("cost_center__description").asc(nulls_last=True)
        ], descending
    if sort_by == "category":
        return [
            F("category__description").desc(nulls_last=True)
            if descending
            else F("category__description").asc(nulls_last=True)
        ], descending
    if sort_by == "kind":
        return ["-kind_sort" if descending else "kind_sort"], descending
    if sort_by == "status":
        return ["-status_sort" if descending else "status_sort"], descending
    field = f"-{sort_by}" if descending else sort_by
    return [field], descending


def _totals_context(entries_queryset=None) -> dict[str, Decimal]:
    def _safe_sum(queryset, field: str) -> Decimal:
        return queryset.aggregate(total=Sum(field))["total"] or Decimal("0.00")

    filtered_entries = entries_queryset if entries_queryset is not None else Entry.objects.all()
    receivables = filtered_entries.receivables()
    payables = filtered_entries.payables()

    receitas_previstas = _safe_sum(receivables, "original_value")
    receitas_realizadas = _safe_sum(receivables.settled(), "received_value")
    despesas_previstas = abs(_safe_sum(payables, "original_value"))
    despesas_realizadas = abs(_safe_sum(payables.settled(), "received_value"))

    return {
        "receitas_previstas": receitas_previstas,
        "receitas_realizadas": receitas_realizadas,
        "receitas_pct": percentage(receitas_realizadas, receitas_previstas),
        "despesas_previstas": despesas_previstas,
        "despesas_realizadas": despesas_realizadas,
        "despesas_pct": percentage(despesas_realizadas, despesas_previstas),
        "resultado_previsto": receitas_previstas - despesas_previstas,
        "resultado_realizado": receitas_realizadas - despesas_realizadas,
        "diff_resultado": (receitas_previstas - despesas_previstas)
        - (receitas_realizadas - despesas_realizadas),
    }


def _parse_month(raw: str) -> tuple[int, int] | None:
    """'2026-10' -> (2026, 10)"""
    match = re.fullmatch(r"([0-9]{4})-([0-9]{2})", raw)
    if not match:
        return None
    year, month = int(match[1]), int(match[2])
    return (year, month) if year >= 1 and 1 <= month <= 12 else None


def _available_months(today: date, selected: str) -> list[dict[str, str]]:
    """Meses com vencimentos, incluindo sempre o atual e o selecionado."""
    values = {
        f"{item:%Y-%m}" for item in Entry.objects.dates("due_date", "month")
    } | {f"{today:%Y-%m}"}
    if selected:
        values.add(selected)
    return [
        {
            "value": value,
            "label": f"{MONTH_LABELS[int(value[5:]) - 1]}/{value[:4]}",
        }
        for value in sorted(values, reverse=True)
    ]


@dataclass(frozen=True)
class EntrySelection:
    """Filtros da listagem e os lançamentos que eles selecionam, já ordenados."""

    entries: EntryQuerySet
    status_counts: dict[str, int]
    search_query: str
    cost_center: int | None
    status: str
    kind: str
    month: str
    sort_by: str
    sort_direction: str


def _select_entries(request: HttpRequest, today: date) -> EntrySelection:
    params = request.GET
    search_query = params.get("q", "").strip()
    cost_center = parse_int(params.get("cost_center"))
    status = params.get("status", "all")
    status = status if status in STATUS_FILTERS else "all"
    kind = params.get("kind", "all")
    kind = kind if kind in {"receber", "pagar"} else "all"
    month = _parse_month(params.get("month", "").strip())
    selected_month = f"{month[0]:04d}-{month[1]:02d}" if month else ""
    sort_by, sort_direction = _normalize_sort(request)

    overdue = Q(payment_date__isnull=True, due_date__lt=today)
    entries = Entry.objects.select_related("category", "cost_center").annotate(
        kind_sort=Case(
            When(original_value__lt=0, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        ),
        status_sort=Case(
            When(overdue, then=Value(0)),
            When(payment_date__isnull=True, then=Value(1)),
            default=Value(2),
            output_field=IntegerField(),
        ),
    )
    if search_query:
        entries = entries.filter(
            Q(description__icontains=search_query)
            | Q(category__description__icontains=search_query)
            | Q(cost_center__description__icontains=search_query)
        )
    if cost_center is not None:
        entries = entries.filter(cost_center_id=cost_center)
    if kind != "all":
        entries = entries.filter(kind_sort=1 if kind == "receber" else 0)
    if month:
        entries = entries.filter(due_date__year=month[0], due_date__month=month[1])

    # As contagens ignoram o próprio filtro de situação.
    status_counts = entries.aggregate(
        all=Count("pk"),
        open=Count("pk", filter=Q(payment_date__isnull=True)),
        overdue=Count("pk", filter=overdue),
        paid=Count("pk", filter=Q(payment_date__isnull=False)),
    )
    if status == "open":
        entries = entries.filter(payment_date__isnull=True)
    elif status == "overdue":
        entries = entries.filter(overdue)
    elif status == "paid":
        entries = entries.filter(payment_date__isnull=False)

    order_by_fields, _ = _column_order(sort_by, sort_direction)
    # No empate (ex.: todos os em aberto, sem data de pagamento), vence antes
    # quem aparece antes.
    entries = entries.order_by(*order_by_fields, "due_date", "-created_at", "-pk")
    return EntrySelection(
        entries=entries,
        status_counts=status_counts,
        search_query=search_query,
        cost_center=cost_center,
        status=status,
        kind=kind,
        month=selected_month,
        sort_by=sort_by,
        sort_direction=sort_direction,
    )


def _entries_page_context(
    request: HttpRequest,
    *,
    form: EntryForm | None = None,
    editing_entry: Entry | None = None,
) -> dict[str, Any]:
    if form is None:
        form = (
            EntryForm(instance=editing_entry)
            if editing_entry
            else EntryCreateForm(initial={"due_date": timezone.localdate()})
        )
    today = timezone.localdate()
    params = request.GET
    selection = _select_entries(request, today)
    entries = selection.entries
    search_query = selection.search_query
    cost_center = selection.cost_center
    status = selection.status
    kind = selection.kind
    selected_month = selection.month
    sort_by, sort_direction = selection.sort_by, selection.sort_direction
    descending = sort_direction == "desc"

    page_obj = Paginator(entries, 10).get_page(params.get("page", 1))
    page_entries = list(page_obj.object_list)
    for entry in page_entries:
        entry.is_overdue = not entry.payment_date and entry.due_date < today

    filters = {
        "q": search_query,
        "cost_center": cost_center,
        "status": "" if status == "all" else status,
        "kind": "" if kind == "all" else kind,
        "month": selected_month,
    }
    sorting = {"sort": sort_by, "dir": sort_direction}
    current_query = build_querystring(
        **filters,
        sort="" if sort_by == DEFAULT_SORT_BY else sort_by,
        dir="" if sort_direction == DEFAULT_SORT_DIRECTION else sort_direction,
        page=page_obj.number if page_obj.number > 1 else "",
    )
    edit_query_suffix = f"?{current_query}" if current_query else ""
    list_url = reverse("entries:list") + edit_query_suffix
    return {
        "form": form,
        "form_values": form_values(form),
        "form_errors": form.errors,
        "form_action": reverse("entries:edit", args=[editing_entry.pk])
        if editing_entry
        else reverse("entries:create"),
        "form_visible": editing_entry is not None or form.is_bound,
        "editing_entry": editing_entry,
        "show_repeat": True,
        "repeat_intervals": EntryCreateForm.base_fields["repeat_interval"].choices,
        "repeat_max": EntryCreateForm.MAX_REPEATS,
        "entries": page_entries,
        "page_obj": page_obj,
        "total_filtered_count": page_obj.paginator.count,
        "search_query": search_query,
        "selected_cost_center": "" if cost_center is None else str(cost_center),
        "selected_status": status,
        "selected_kind": kind,
        "selected_month": selected_month,
        "available_months": _available_months(today, selected_month),
        "status_counts": selection.status_counts,
        "status_links": {
            name: build_querystring(
                **{**filters, "status": "" if name == "all" else name},
                **sorting,
                page=1,
            )
            for name in STATUS_FILTERS
        },
        "has_active_filters": any(filters.values()),
        "current_entries_url": safe_return_to(request, list_url),
        "edit_query_suffix": edit_query_suffix,
        "cost_centers": CostCenter.objects.order_by("description"),
        "categories": Category.objects.order_by("description"),
        "payment_methods": Entry.PaymentMethod.values,
        "sort_by": sort_by,
        "sort_direction": sort_direction,
        "sort_links": {
            column: build_querystring(
                **filters,
                sort=column,
                dir="desc" if sort_by == column and not descending else "asc",
                page=1,
            )
            for column in SORTABLE_COLUMNS
        },
        "pagination_links": pagination_links(page_obj, **filters, **sorting),
        **_totals_context(entries),
    }


@login_required
@require_GET
def entry_list(request: HttpRequest) -> HttpResponse:
    return render(request, "entries/entry_list.html", _entries_page_context(request))


@login_required
@require_GET
def entry_print(request: HttpRequest) -> HttpResponse:
    """PDF com todos os lançamentos do filtro atual, sem paginação."""
    today = timezone.localdate()
    selection = _select_entries(request, today)
    filters = []
    if selection.search_query:
        filters.append(("Busca", selection.search_query))
    if selection.month:
        year, month = selection.month.split("-")
        filters.append(("Vencimento", f"{MONTH_LABELS[int(month) - 1]}/{year}"))
    if selection.status != "all":
        filters.append(("Status", STATUS_LABELS[selection.status]))
    if selection.kind != "all":
        filters.append(("Tipo", KIND_LABELS[selection.kind]))
    if selection.cost_center is not None:
        cost_center = CostCenter.objects.filter(pk=selection.cost_center).first()
        filters.append(
            ("Centro de custo", cost_center.description if cost_center else "inexistente")
        )

    pdf = build_entries_report(
        selection.entries,
        filters=filters,
        totals=_totals_context(selection.entries),
        generated_at=timezone.localtime(),
        today=today,
    )
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="lancamentos_{today:%Y-%m-%d}.pdf"'
    )
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_GET
def entry_summary(request: HttpRequest) -> HttpResponse:
    return render(request, "entries/partials/entry_summary.html", _totals_context())


@login_required
@require_POST
def entry_create(request: HttpRequest) -> HttpResponse:
    form = EntryCreateForm(request.POST, request.FILES)
    if form.is_valid():
        entries = form.save_all()
        if len(entries) > 1:
            message = (
                f"{len(entries)} lançamentos criados, com vencimentos de "
                f"{entries[0].due_date:%d/%m/%Y} a {entries[-1].due_date:%d/%m/%Y}."
            )
        else:
            message = f"Lançamento '{entries[0].description}' criado com sucesso."
        messages.success(request, message)
        return redirect(safe_return_to(request, reverse("entries:list")))

    messages.error(request, "Corrija os erros antes de salvar.")
    return render(
        request,
        "entries/entry_list.html",
        _entries_page_context(request, form=form),
        status=400,
    )


@login_required
@require_http_methods(["GET", "POST"])
def entry_edit(request: HttpRequest, pk: int) -> HttpResponse:
    entry = get_object_or_404(Entry, pk=pk)
    if request.method == "POST":
        form = EntryForm(request.POST, request.FILES, instance=entry)
        if form.is_valid():
            entry = form.save()
            messages.success(request, f"Lançamento '{entry.description}' atualizado.")
            return redirect(safe_return_to(request, reverse("entries:list")))
        messages.error(request, "Corrija os erros antes de salvar.")
        return render(
            request,
            "entries/entry_list.html",
            _entries_page_context(request, form=form, editing_entry=entry),
            status=400,
        )

    return render(
        request,
        "entries/entry_list.html",
        _entries_page_context(request, editing_entry=entry),
    )


@login_required
@require_POST
def entry_delete(request: HttpRequest, pk: int) -> HttpResponse:
    entry = get_object_or_404(Entry, pk=pk)
    entry.delete()
    messages.success(request, "Lançamento removido.")
    return redirect(safe_return_to(request, reverse("entries:list")))


@login_required
@require_POST
def entry_toggle_paid(request: HttpRequest, pk: int) -> HttpResponse:
    """Liquida hoje pelo valor original ou reabre um lançamento já liquidado."""
    entry = get_object_or_404(Entry, pk=pk)
    if entry.payment_date:
        entry.payment_date = None
        entry.received_value = None
        message = f"Lançamento '{entry.description}' marcado como em aberto."
        level = messages.INFO
    else:
        entry.payment_date = timezone.localdate()
        entry.received_value = entry.original_value
        message = f"Lançamento '{entry.description}' marcado como liquidado."
        level = messages.SUCCESS
    entry.save(update_fields=["payment_date", "received_value", "updated_at"])
    messages.add_message(request, level, message)
    return redirect(safe_return_to(request, reverse("home")))


@login_required
@require_http_methods(["GET", "POST"])
def entry_quick(request: HttpRequest) -> HttpResponse:
    """Cadastro rápido pensado para tablet/celular."""
    status = 200
    if request.method == "POST":
        form = QuickEntryForm(request.POST)
        if form.is_valid():
            entry = form.save()
            messages.success(request, f"Lançamento '{entry.description}' salvo.")
            return redirect("entries:quick")
        status = 400
    else:
        form = QuickEntryForm()
    return render(request, "entries/entry_quick.html", {"form": form}, status=status)


@login_required
@require_POST
def entry_clone(request: HttpRequest, pk: int) -> HttpResponse:
    entry = get_object_or_404(Entry, pk=pk)
    # Preserve all user-provided fields while letting auto fields regenerate.
    excluded_fields = {Entry._meta.pk.attname, Entry._meta.pk.name, "created_at", "updated_at"}
    clone_data = {
        field.name: getattr(entry, field.name)
        for field in Entry._meta.fields
        if field.name not in excluded_fields
    }
    cloned_entry = Entry.objects.create(**clone_data)
    messages.success(request, f"Lançamento '{entry.description}' clonado com sucesso.")
    return redirect("entries:edit", cloned_entry.pk)
