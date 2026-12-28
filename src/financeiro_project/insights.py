"""Indicadores da aba Insights do dashboard."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Q, QuerySet, Sum
from django.db.models.functions import TruncMonth

from cartao.models import Cartao, Gasto, PagamentoFatura
from core.defaults import FALLBACK_LABEL
from entries.models import Entry, InboxItem

SAVINGS_TARGET = Decimal("20")
HISTORY_MONTHS = 6
CATEGORY_ALERT_PCT = Decimal("25")
CARD_PROJECTION_MONTHS = 6
CARD_LIMIT_ALERT_PCT = Decimal("80")
UPCOMING_DAYS = 7
PROJECTION_DAYS = 90
PROJECTION_PERIOD_DAYS = 30
ZERO = Decimal("0.00")


def _shift_month(year: int, month: int, offset: int) -> tuple[int, int]:
    zero_index = (year * 12) + (month - 1) + offset
    return zero_index // 12, (zero_index % 12) + 1


def _month_start(today: date, offset: int = 0) -> date:
    return date(*_shift_month(today.year, today.month, offset), 1)


def _pct(part: Decimal, whole: Decimal) -> Decimal | None:
    if not whole:
        return None
    return (part / whole * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _savings(entries: QuerySet[Entry], today: date) -> dict[str, object]:
    """Taxa de poupança: quanto do recebido no mês sobrou após os pagamentos."""
    start = _month_start(today, -HISTORY_MONTHS)
    rows = (
        entries.filter(payment_date__gte=start, received_value__isnull=False)
        .annotate(month=TruncMonth("payment_date"))
        .values("month")
        .annotate(
            recebido=Sum("received_value", filter=Q(received_value__gt=0)),
            pago=Sum("received_value", filter=Q(received_value__lt=0)),
        )
    )
    by_month = {
        (row["month"].year, row["month"].month): (
            row["recebido"] or ZERO,
            abs(row["pago"] or ZERO),
        )
        for row in rows
    }

    months = []
    for offset in range(-HISTORY_MONTHS, 1):
        start_of = _month_start(today, offset)
        recebido, pago = by_month.get((start_of.year, start_of.month), (ZERO, ZERO))
        months.append(
            {
                "label": start_of.strftime("%m/%Y"),
                "recebido": recebido,
                "pago": pago,
                "sobra": recebido - pago,
                "taxa": _pct(recebido - pago, recebido),
            }
        )

    current = months[-1]
    previous = months[-4:-1]
    prev_recebido = sum((m["recebido"] for m in previous), ZERO)
    prev_sobra = sum((m["sobra"] for m in previous), ZERO)
    return {
        "atual": current,
        "media_3m": _pct(prev_sobra, prev_recebido),
        "meta": SAVINGS_TARGET,
        "meses": months,
    }


def _categories(entries: QuerySet[Entry], today: date) -> list[dict[str, object]]:
    """Gasto do mês por categoria contra a média dos meses anteriores."""
    current_start = _month_start(today)
    history_start = _month_start(today, -HISTORY_MONTHS)
    payables = entries.filter(
        received_value__lt=0,
        payment_date__gte=history_start,
    )
    rows = payables.values("category__description").annotate(
        atual=Sum("received_value", filter=Q(payment_date__gte=current_start)),
        historico=Sum("received_value", filter=Q(payment_date__lt=current_start)),
    )

    result = []
    for row in rows:
        atual = abs(row["atual"] or ZERO)
        media = (abs(row["historico"] or ZERO) / HISTORY_MONTHS).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if not atual and not media:
            continue
        variacao = _pct(atual - media, media)
        result.append(
            {
                "categoria": row["category__description"],
                "atual": atual,
                "media": media,
                "variacao": variacao,
                "alerta": variacao is not None and variacao >= CATEGORY_ALERT_PCT,
            }
        )
    result.sort(key=lambda item: (item["atual"], item["media"]), reverse=True)
    total = sum((item["atual"] for item in result), ZERO)
    for item in result:
        item["participacao"] = _pct(item["atual"], total) or Decimal("0")
    return result


def _top_payments(entries: QuerySet[Entry], today: date) -> list[Entry]:
    return list(
        entries.filter(
            received_value__lt=0,
            payment_date__gte=_month_start(today),
        )
        .select_related("category")
        .order_by("received_value")[:5]
    )


def _attention(
    all_entries: QuerySet[Entry],
    open_entries: QuerySet[Entry],
    gastos: QuerySet[Gasto],
    today: date,
) -> list[dict[str, object]]:
    """Pendências que pedem uma ação hoje."""
    payables = open_entries.payables()
    vencidos = payables.filter(due_date__lt=today).aggregate(
        total=Sum("original_value"), qtd=Count("id")
    )
    proximos = payables.filter(
        due_date__gte=today, due_date__lte=today + timedelta(days=UPCOMING_DAYS)
    ).aggregate(total=Sum("original_value"), qtd=Count("id"))
    receber_vencido = (
        open_entries.receivables()
        .filter(due_date__lt=today)
        .aggregate(total=Sum("original_value"), qtd=Count("id"))
    )
    sem_categoria = all_entries.filter(category__description=FALLBACK_LABEL).count()
    inbox_pendente = InboxItem.objects.filter(status=InboxItem.Status.PENDING).count()
    nao_conciliados = gastos.filter(conciliado=False).count()

    items = [
        {
            "nivel": "danger",
            "icone": "bi-exclamation-octagon",
            "titulo": "Contas a pagar vencidas",
            "qtd": vencidos["qtd"],
            "valor": abs(vencidos["total"] or ZERO),
            "link": "entries:list",
            "query": "status=open&kind=pagar",
        },
        {
            "nivel": "warning",
            "icone": "bi-calendar-event",
            "titulo": f"A pagar nos próximos {UPCOMING_DAYS} dias",
            "qtd": proximos["qtd"],
            "valor": abs(proximos["total"] or ZERO),
            "link": "entries:list",
            "query": "status=open&kind=pagar",
        },
        {
            "nivel": "warning",
            "icone": "bi-cash-coin",
            "titulo": "Recebimentos atrasados",
            "qtd": receber_vencido["qtd"],
            "valor": abs(receber_vencido["total"] or ZERO),
            "link": "entries:list",
            "query": "status=open&kind=receber",
        },
        {
            "nivel": "info",
            "icone": "bi-inbox",
            "titulo": "Itens pendentes na Inbox",
            "qtd": inbox_pendente,
            "valor": None,
            "link": "entries:inbox_list",
            "query": "",
        },
        {
            "nivel": "info",
            "icone": "bi-credit-card",
            "titulo": "Gastos do cartão a conciliar",
            "qtd": nao_conciliados,
            "valor": None,
            "link": "cartao:gasto_revisao",
            "query": "",
        },
        {
            "nivel": "info",
            "icone": "bi-tag",
            "titulo": "Lançamentos com categoria a definir",
            "qtd": sem_categoria,
            "valor": None,
            "link": "entries:list",
            "query": "",
        },
    ]
    return [item for item in items if item["qtd"]]


def _future_installments(
    gastos: QuerySet[Gasto], today: date
) -> dict[tuple[int, int, int], Decimal]:
    """Parcelas a partir da fatura do mês atual: (cartão, ano, mês) -> total."""
    first_month = (today.year, today.month)
    totals: dict[tuple[int, int, int], Decimal] = defaultdict(lambda: ZERO)
    for gasto in gastos.select_related("cartao"):
        for parcela in gasto.parcelas_projetadas():
            mes, ano = (int(part) for part in parcela["competencia"].split("/"))
            if (ano, mes) < first_month:
                continue
            totals[(gasto.cartao_id, ano, mes)] += Decimal(str(parcela["valor"]))
    return totals


def _cards(
    installments: dict[tuple[int, int, int], Decimal], today: date
) -> dict[str, object]:
    """Parcelas já comprometidas nas próximas faturas e uso do limite."""
    labels = [
        _month_start(today, offset).strftime("%m/%Y")
        for offset in range(CARD_PROJECTION_MONTHS)
    ]
    per_month: dict[str, Decimal] = {label: ZERO for label in labels}
    committed: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for (cartao_id, ano, mes), valor in installments.items():
        committed[cartao_id] += valor
        label = f"{mes:02d}/{ano}"
        if label in per_month:
            per_month[label] += valor

    cartoes = []
    for cartao in Cartao.objects.order_by("nome_apelido"):
        usado = committed.get(cartao.pk, ZERO)
        uso = _pct(usado, cartao.limite_total) or Decimal("0")
        cartoes.append(
            {
                "nome": cartao.nome_apelido,
                "limite": cartao.limite_total,
                "comprometido": usado,
                "uso": uso,
                "uso_barra": min(uso, Decimal("100")),
                "alerta": uso >= CARD_LIMIT_ALERT_PCT,
            }
        )

    return {
        "labels": labels,
        "valores": [float(per_month[label]) for label in labels],
        "meses": [{"label": label, "valor": per_month[label]} for label in labels],
        "cartoes": cartoes,
    }


def _cash_projection(
    open_entries: QuerySet[Entry],
    installments: dict[tuple[int, int, int], Decimal],
    today: date,
) -> dict[str, object]:
    """Fluxo acumulado dos próximos 90 dias, a partir de zero.

    Entram os lançamentos em aberto (os vencidos contam hoje, pois ainda serão
    pagos) e as faturas do cartão no dia de vencimento. Fatura já vencida é
    tida como paga, e fatura com pagamento lançado já está nos lançamentos.
    """
    end = today + timedelta(days=PROJECTION_DAYS)
    daily_in: dict[date, Decimal] = defaultdict(lambda: ZERO)
    daily_out: dict[date, Decimal] = defaultdict(lambda: ZERO)
    daily_card: dict[date, Decimal] = defaultdict(lambda: ZERO)

    for due_date, value in open_entries.filter(due_date__lte=end).values_list(
        "due_date", "original_value"
    ):
        day = max(due_date, today)
        if value >= 0:
            daily_in[day] += value
        else:
            daily_out[day] += abs(value)

    cartoes = Cartao.objects.in_bulk({key[0] for key in installments})
    lancadas = set(PagamentoFatura.objects.values_list("cartao_id", "ano", "mes"))
    for (cartao_id, ano, mes), valor in installments.items():
        if (cartao_id, ano, mes) in lancadas:
            continue
        vencimento = cartoes[cartao_id].vencimento_para_competencia(ano, mes)
        if today <= vencimento <= end:
            daily_card[vencimento] += valor

    periodos = []
    for numero in range(PROJECTION_DAYS // PROJECTION_PERIOD_DAYS):
        periodos.append(
            {
                # O primeiro período inclui hoje: dias 0-30, 31-60, 61-90.
                "inicio": today
                + timedelta(days=numero * PROJECTION_PERIOD_DAYS + (numero > 0)),
                "fim": today + timedelta(days=(numero + 1) * PROJECTION_PERIOD_DAYS),
                "entradas": ZERO,
                "saidas": ZERO,
                "cartao": ZERO,
                "acumulado": ZERO,
            }
        )

    labels: list[str] = []
    series: list[float] = []
    saldo = ZERO
    menor = {"valor": ZERO, "data": today}
    primeiro_negativo: date | None = None
    for index in range(PROJECTION_DAYS + 1):
        day = today + timedelta(days=index)
        periodo = periodos[max(index - 1, 0) // PROJECTION_PERIOD_DAYS]
        periodo["entradas"] += daily_in[day]
        periodo["saidas"] += daily_out[day]
        periodo["cartao"] += daily_card[day]
        saldo += daily_in[day] - daily_out[day] - daily_card[day]
        periodo["acumulado"] = saldo
        if saldo < menor["valor"]:
            menor = {"valor": saldo, "data": day}
        if saldo < 0 and primeiro_negativo is None:
            primeiro_negativo = day
        labels.append(day.strftime("%d/%m"))
        series.append(float(saldo))

    for periodo in periodos:
        periodo["resultado"] = (
            periodo["entradas"] - periodo["saidas"] - periodo["cartao"]
        )

    return {
        "dias": PROJECTION_DAYS,
        "fim": end,
        "entradas": sum((p["entradas"] for p in periodos), ZERO),
        "saidas": sum((p["saidas"] for p in periodos), ZERO),
        "cartao": sum((p["cartao"] for p in periodos), ZERO),
        "saldo_final": saldo,
        "menor": menor,
        "primeiro_negativo": primeiro_negativo,
        "periodos": periodos,
        "labels": labels,
        "serie": series,
    }


def insights_context(cost_center_id: int | None, today: date) -> dict[str, object]:
    all_entries = Entry.objects.all()
    gastos = Gasto.objects.all()
    if cost_center_id is not None:
        all_entries = all_entries.filter(cost_center_id=cost_center_id)
        gastos = gastos.filter(cost_center_id=cost_center_id)
    entries = all_entries.settled()
    open_entries = all_entries.open()

    categorias = _categories(entries, today)
    installments = _future_installments(gastos, today)
    return {
        "poupanca": _savings(entries, today),
        "categorias": categorias,
        "categorias_alerta": [c for c in categorias if c["alerta"]],
        "top_pagamentos": _top_payments(entries, today),
        "atencao": _attention(all_entries, open_entries, gastos, today),
        "cartao": _cards(installments, today),
        "projecao": _cash_projection(open_entries, installments, today),
        "mes_atual": today.strftime("%m/%Y"),
    }
