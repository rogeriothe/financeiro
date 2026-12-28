from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, ProtectedError, Q, Sum
from django.http import FileResponse, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from configuracoes.models import BackgroundTask
from configuracoes.services import active_ai, enqueue, task_message
from core.models import Category
from core.web import (
    build_querystring,
    form_values,
    pagination_links,
    parse_int,
    percentage,
    safe_return_to,
)
from entries.models import CostCenter

from .forms import CartaoForm, FaturaImportForm, GastoForm
from .models import Cartao, CompetenciaFatura, FaturaPdf, Gasto, PagamentoFatura
from .services import (
    InvoiceImportService,
    PagamentoFaturaError,
    aplicar_nas_parcelas,
    lancar_pagamento_fatura,
    parcelas_da_compra,
    store_invoice_pdf,
)

DEFAULT_SORT_BY = "data_compra"
DEFAULT_SORT_DIRECTION = "desc"
SORTABLE_COLUMNS = {
    "data_compra",
    "descricao",
    "cartao",
    "categoria",
    "cost_center",
    "competencia",
    "parcela_atual",
    "valor_total",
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


def _column_order(sort_by: str, sort_direction: str) -> tuple[list[str], bool]:
    descending = sort_direction == "desc"
    if sort_by == "cartao":
        return [
            F("cartao__nome_apelido").desc(nulls_last=True)
            if descending
            else F("cartao__nome_apelido").asc(nulls_last=True)
        ], descending
    if sort_by == "categoria":
        return [
            F("categoria__description").desc(nulls_last=True)
            if descending
            else F("categoria__description").asc(nulls_last=True)
        ], descending
    if sort_by == "cost_center":
        return [
            F("cost_center__description").desc(nulls_last=True)
            if descending
            else F("cost_center__description").asc(nulls_last=True)
        ], descending
    field = f"-{sort_by}" if descending else sort_by
    return [field], descending


def _competencia_key(label: str) -> tuple[str, str]:
    """'02/2026' -> ('2026', '02'), para ordenar cronologicamente."""
    mes, ano = label.split("/")
    return ano, mes


def _competencias_disponiveis() -> list[str]:
    labels = {
        item["competencia"]
        for gasto in Gasto.objects.select_related("cartao").all()
        for item in gasto.parcelas_projetadas()
    }
    return sorted(labels, key=_competencia_key)


def _competencia_padrao() -> str:
    return timezone.localdate().strftime("%m/%Y")


def _cartao_context(
    form: CartaoForm | None = None,
    editing_cartao: Cartao | None = None,
) -> dict[str, Any]:
    if form is None:
        form = CartaoForm(instance=editing_cartao)
    zero = Decimal("0.00")
    cartoes = []
    for cartao in Cartao.objects.order_by("nome_apelido").annotate(
        total_gastos=Sum("gastos__valor_total")
    ):
        utilizado = cartao.total_gastos or zero
        cartoes.append(
            {
                "id": cartao.pk,
                "nome_apelido": cartao.nome_apelido,
                "dia_fechamento": cartao.dia_fechamento,
                "dia_vencimento": cartao.dia_vencimento,
                "limite_total": cartao.limite_total,
                "limite_utilizado": utilizado,
                "limite_disponivel": cartao.limite_total - utilizado,
                "uso_pct": percentage(utilizado, cartao.limite_total),
            }
        )
    total_limite = sum((c["limite_total"] for c in cartoes), zero)
    total_utilizado = sum((c["limite_utilizado"] for c in cartoes), zero)
    return {
        "cartoes": cartoes,
        "total_limite": total_limite,
        "total_utilizado": total_utilizado,
        "total_disponivel": total_limite - total_utilizado,
        "total_uso_pct": percentage(total_utilizado, total_limite),
        "editing_cartao": editing_cartao,
        "form_visible": editing_cartao is not None or form.is_bound,
        "form": form,
        "form_values": form_values(form),
        "form_errors": form.errors,
        "form_action": reverse("cartao:cartao_edit", args=[editing_cartao.pk])
        if editing_cartao
        else reverse("cartao:cartao_create"),
    }


def _sorted_by_competencia(gastos, descending: bool) -> list[Gasto]:
    """A competência é calculada; não dá para ordenar por ela no banco."""
    return sorted(
        gastos,
        key=lambda gasto: _competencia_key(gasto.competencia_label),
        reverse=descending,
    )


def _gasto_context(
    request: HttpRequest,
    *,
    form: GastoForm | None = None,
    editing_gasto: Gasto | None = None,
) -> dict[str, Any]:
    if form is None:
        form = (
            GastoForm(instance=editing_gasto)
            if editing_gasto
            else GastoForm(initial={"data_compra": timezone.localtime()})
        )
    params = request.GET
    search_query = params.get("q", "").strip()
    cartao_id = parse_int(params.get("cartao"))
    categoria_id = parse_int(params.get("categoria"))
    competencia = params.get("competencia", "").strip()
    sort_by, sort_direction = _normalize_sort(request)

    gastos = Gasto.objects.select_related("cartao", "categoria", "cost_center")
    if search_query:
        gastos = gastos.filter(
            Q(descricao__icontains=search_query)
            | Q(categoria__description__icontains=search_query)
            | Q(cost_center__description__icontains=search_query)
        )
    if cartao_id is not None:
        gastos = gastos.filter(cartao_id=cartao_id)
    if categoria_id is not None:
        gastos = gastos.filter(categoria_id=categoria_id)

    by_competencia = sort_by == "competencia"
    order_by = [] if by_competencia else _column_order(sort_by, sort_direction)[0]
    gastos = gastos.order_by(*order_by, "-data_compra", "-pk")
    if competencia:
        gastos = [
            gasto
            for gasto in gastos
            if any(
                parcela["competencia"] == competencia
                for parcela in gasto.parcelas_projetadas()
            )
        ]
    if by_competencia:
        gastos = _sorted_by_competencia(gastos, sort_direction == "desc")

    zero = Decimal("0.00")
    if competencia:
        # Na competência conta só a parcela daquele mês, não a compra inteira.
        total_filtrado = sum((gasto.valor_parcela for gasto in gastos), zero)
    elif isinstance(gastos, list):
        total_filtrado = sum((gasto.valor_total for gasto in gastos), zero)
    else:
        total_filtrado = gastos.aggregate(total=Sum("valor_total"))["total"] or zero
    page_obj = Paginator(gastos, 10).get_page(params.get("page", 1))
    page_gastos = list(page_obj.object_list)

    cartoes = Cartao.objects.order_by("nome_apelido")
    # Os cards seguem os filtros: limite dos cartões filtrados, uso dos gastos
    # filtrados.
    cartoes_filtrados = (
        cartoes.filter(pk=cartao_id) if cartao_id is not None else cartoes
    )
    limite_total = (
        cartoes_filtrados.aggregate(total=Sum("limite_total"))["total"] or zero
    )
    limite_utilizado = total_filtrado

    filters = {
        "q": search_query,
        "cartao": cartao_id,
        "categoria": categoria_id,
        "competencia": competencia,
    }
    sorting = {"sort": sort_by, "dir": sort_direction}
    current_query = build_querystring(
        **filters,
        sort="" if sort_by == DEFAULT_SORT_BY else sort_by,
        dir="" if sort_direction == DEFAULT_SORT_DIRECTION else sort_direction,
        page=page_obj.number if page_obj.number > 1 else "",
    )
    edit_query_suffix = f"?{current_query}" if current_query else ""
    list_url = reverse("cartao:gasto_list") + edit_query_suffix
    import_task = parse_int(params.get("import_task"))
    return {
        "form": form,
        "form_values": form_values(form),
        "form_errors": form.errors,
        "form_visible": editing_gasto is not None or form.is_bound,
        "form_action": reverse("cartao:gasto_edit", args=[editing_gasto.pk])
        if editing_gasto
        else reverse("cartao:gasto_create"),
        "editing_gasto": editing_gasto,
        "active_import_task": BackgroundTask.objects.filter(pk=import_task).first()
        if import_task
        else None,
        "active_ai": active_ai(),
        "gastos": page_gastos,
        "page_obj": page_obj,
        "total_filtered_count": page_obj.paginator.count,
        "total_filtered_valor": total_filtrado,
        "total_gastos": sum((gasto.valor_total for gasto in page_gastos), zero),
        "has_active_filters": any(filters.values()),
        "current_gastos_url": safe_return_to(request, list_url),
        "edit_query_suffix": edit_query_suffix,
        "revisao_query": build_querystring(cartao=cartao_id, competencia=competencia),
        "cartoes": cartoes,
        "categorias": Category.objects.order_by("description"),
        "cost_centers": CostCenter.objects.order_by("description"),
        "competencias": _competencias_disponiveis(),
        "selected_cartao": "" if cartao_id is None else str(cartao_id),
        "selected_categoria": "" if categoria_id is None else str(categoria_id),
        "selected_competencia": competencia,
        "limite_total": limite_total,
        "limite_cartao": cartoes_filtrados.first() if cartao_id is not None else None,
        "limite_utilizado": limite_utilizado,
        "limite_uso_pct": percentage(limite_utilizado, limite_total),
        "search_query": search_query,
        "sort_by": sort_by,
        "sort_direction": sort_direction,
        "sort_links": {
            column: build_querystring(
                **filters,
                sort=column,
                dir="asc" if sort_by == column and sort_direction == "desc" else "desc",
            )
            for column in SORTABLE_COLUMNS
        },
        "pagination_links": pagination_links(page_obj, **filters, **sorting),
    }


def _fatura_context(request: HttpRequest) -> dict[str, Any]:
    cartoes = list(Cartao.objects.order_by("nome_apelido"))
    competencias = _competencias_disponiveis()
    # Sem cartão na URL, abre a fatura do primeiro; "cartao=" vazio limpa a seleção.
    default_cartao = str(cartoes[0].pk) if cartoes else ""
    selected_cartao = request.GET.get("cartao", default_cartao).strip()
    selected_competencia = request.GET.get(
        "competencia", _competencia_padrao()
    ).strip()

    fatura = None
    selected_card = None
    if selected_cartao:
        try:
            selected_card = Cartao.objects.get(pk=int(selected_cartao))
            competencia = CompetenciaFatura.from_label(selected_competencia)
            fatura = selected_card.fatura(competencia.ano, competencia.mes)
        except (Cartao.DoesNotExist, ValueError):
            selected_cartao = ""
            fatura = None

    pagamento = None
    if fatura is not None:
        pagamento = (
            PagamentoFatura.objects.select_related("entry")
            .filter(
                cartao=selected_card,
                ano=fatura.competencia.ano,
                mes=fatura.competencia.mes,
            )
            .first()
        )

    return {
        "pagamento": pagamento,
        "pagamento_divergente": (
            pagamento is not None
            and pagamento.entry.original_value_abs != fatura.total
        ),
        "cartoes": cartoes,
        "competencias": competencias,
        "selected_cartao": selected_cartao,
        "selected_competencia": selected_competencia,
        "selected_card": selected_card,
        "fatura": fatura,
        "faturas_pdf": (
            list(selected_card.faturas_pdf.annotate(gastos_count=Count("gastos")))
            if selected_card
            else []
        ),
    }


@login_required
@require_GET
def cartao_list(request: HttpRequest) -> HttpResponse:
    return render(request, "cartao/cartao_list.html", _cartao_context())


@login_required
@require_POST
def cartao_create(request: HttpRequest) -> HttpResponse:
    form = CartaoForm(request.POST)
    if form.is_valid():
        cartao = form.save()
        messages.success(request, f"Cartão '{cartao.nome_apelido}' criado com sucesso.")
        return redirect("cartao:cartao_list")

    messages.error(request, "Corrija os erros do cartão antes de salvar.")
    return render(request, "cartao/cartao_list.html", _cartao_context(form=form), status=400)


@login_required
@require_http_methods(["GET", "POST"])
def cartao_edit(request: HttpRequest, pk: int) -> HttpResponse:
    cartao = get_object_or_404(Cartao, pk=pk)
    if request.method == "POST":
        form = CartaoForm(request.POST, instance=cartao)
        if form.is_valid():
            cartao = form.save()
            messages.success(request, f"Cartão '{cartao.nome_apelido}' atualizado.")
            return redirect("cartao:cartao_list")
        messages.error(request, "Corrija os erros do cartão antes de salvar.")
        return render(
            request,
            "cartao/cartao_list.html",
            _cartao_context(form=form, editing_cartao=cartao),
            status=400,
        )
    return render(
        request,
        "cartao/cartao_list.html",
        _cartao_context(editing_cartao=cartao),
    )


@login_required
@require_POST
def cartao_delete(request: HttpRequest, pk: int) -> HttpResponse:
    cartao = get_object_or_404(Cartao, pk=pk)
    try:
        cartao.delete()
    except ProtectedError:
        messages.error(
            request,
            "Não é possível excluir um cartão que possui gastos vinculados.",
        )
    else:
        messages.success(request, "Cartão removido.")
    return redirect("cartao:cartao_list")


@login_required
@require_GET
def gasto_list(request: HttpRequest) -> HttpResponse:
    return render(request, "cartao/gasto_list.html", _gasto_context(request))


@login_required
@require_GET
def fatura_list(request: HttpRequest) -> HttpResponse:
    return render(request, "cartao/fatura_list.html", _fatura_context(request))


@login_required
@require_POST
def fatura_lancar_pagamento(request: HttpRequest) -> HttpResponse:
    cartao = get_object_or_404(Cartao, pk=parse_int(request.POST.get("cartao")) or 0)
    label = request.POST.get("competencia", "").strip()
    fatura_url = (
        reverse("cartao:fatura_list")
        + "?"
        + build_querystring(cartao=cartao.pk, competencia=label)
    )
    try:
        competencia = CompetenciaFatura.from_label(label)
        entry = lancar_pagamento_fatura(cartao, competencia)
    except ValueError:
        messages.error(request, "Competência inválida.")
    except PagamentoFaturaError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"Lançamento '{entry.description}' criado: R$ {entry.original_value_abs}"
            f" a pagar em {entry.due_date:%d/%m/%Y}.",
        )
    return redirect(fatura_url)


@login_required
@require_POST
def gasto_create(request: HttpRequest) -> HttpResponse:
    form = GastoForm(request.POST)
    if form.is_valid():
        gasto = form.save()
        messages.success(request, f"Gasto '{gasto.descricao}' criado com sucesso.")
        return redirect(safe_return_to(request, reverse("cartao:gasto_list")))

    messages.error(request, "Corrija os erros do gasto antes de salvar.")
    return render(
        request,
        "cartao/gasto_list.html",
        _gasto_context(request, form=form),
        status=400,
    )


@login_required
@require_POST
def gasto_import(request: HttpRequest) -> HttpResponse:
    import_form = FaturaImportForm(request.POST, request.FILES)
    if not import_form.is_valid():
        for errors in import_form.errors.values():
            messages.error(request, errors[0])
        return redirect("cartao:gasto_list")

    cartao = import_form.cleaned_data["cartao"]
    pdf_file = import_form.cleaned_data["pdf_file"]
    # O upload é descartado ao fim da requisição; a tarefa recebe uma cópia.
    content = pdf_file.read()
    filename = pdf_file.name
    fatura_pdf = store_invoice_pdf(cartao=cartao, content=content, filename=filename)

    def run() -> tuple[str, int]:
        result = InvoiceImportService().import_pdf(
            cartao=cartao,
            uploaded_file=BytesIO(content),
            filename=filename,
            fatura_pdf=fatura_pdf,
        )
        summary = (
            f"Importação concluída: {result.imported_count} parcela(s) lançada(s) "
            f"e {result.ignored_count} linha(s) ignorada(s) ou já importada(s)."
        )
        return summary, result.imported_count

    task = enqueue(
        kind=BackgroundTask.Kind.PDF_IMPORT,
        title=f"{cartao.nome_apelido} · {filename}",
        func=run,
    )
    task_message(request, task, f"Importação de '{filename}' em segundo plano.")
    return redirect(f"{reverse('cartao:gasto_list')}?import_task={task.pk}")


@login_required
@require_http_methods(["GET", "POST"])
def gasto_edit(request: HttpRequest, pk: int) -> HttpResponse:
    gasto = get_object_or_404(Gasto.objects.select_related("cartao", "categoria"), pk=pk)
    if request.method == "POST":
        form = GastoForm(request.POST, instance=gasto)
        if form.is_valid():
            gasto = form.save()
            messages.success(request, f"Gasto '{gasto.descricao}' atualizado.")
            return redirect(safe_return_to(request, reverse("cartao:gasto_list")))
        messages.error(request, "Corrija os erros do gasto antes de salvar.")
        return render(
            request,
            "cartao/gasto_list.html",
            _gasto_context(request, form=form, editing_gasto=gasto),
            status=400,
        )
    return render(
        request,
        "cartao/gasto_list.html",
        _gasto_context(request, editing_gasto=gasto),
    )


def _filtros_revisao(request: HttpRequest) -> dict[str, Any]:
    # No POST os filtros vêm com prefixo: "cartao" é o campo do formulário.
    if request.method == "POST":
        params, prefix = request.POST, "filtro_"
    else:
        params, prefix = request.GET, ""
    return {
        "cartao": parse_int(params.get(f"{prefix}cartao")),
        "competencia": params.get(f"{prefix}competencia", "").strip(),
    }


def _fila_revisao(filtros: dict[str, Any]) -> list[int]:
    """Gastos não conciliados, da compra mais antiga para a mais recente."""
    gastos = Gasto.objects.select_related("cartao").filter(conciliado=False)
    if filtros["cartao"] is not None:
        gastos = gastos.filter(cartao_id=filtros["cartao"])
    gastos = gastos.order_by("data_compra", "parcela_atual", "pk")
    competencia = filtros["competencia"]
    return [
        gasto.pk
        for gasto in gastos
        if not competencia or gasto.competencia_label == competencia
    ]


def _revisao_url(filtros: dict[str, Any], gasto_id: int | None = None) -> str:
    query = build_querystring(**filtros, gasto=gasto_id)
    url = reverse("cartao:gasto_revisao")
    return f"{url}?{query}" if query else url


def _vizinhos(fila: list[int], gasto_id: int) -> tuple[int | None, int | None]:
    index = fila.index(gasto_id)
    anterior = fila[index - 1] if index > 0 else None
    proximo = fila[index + 1] if index + 1 < len(fila) else None
    return anterior, proximo


def _revisao_context(
    filtros: dict[str, Any],
    fila: list[int],
    gasto: Gasto | None,
    form: GastoForm | None = None,
) -> dict[str, Any]:
    filtros_query = build_querystring(**filtros)
    context: dict[str, Any] = {
        "gasto": gasto,
        "total_fila": len(fila),
        "cartoes": Cartao.objects.order_by("nome_apelido"),
        "competencias": _competencias_disponiveis(),
        "selected_cartao": "" if filtros["cartao"] is None else str(filtros["cartao"]),
        "selected_competencia": filtros["competencia"],
        "has_active_filters": any(value not in ("", None) for value in filtros.values()),
        "gastos_url": reverse("cartao:gasto_list")
        + (f"?{filtros_query}" if filtros_query else ""),
    }
    if gasto is None:
        return context
    if form is None:
        form = GastoForm(instance=gasto)
    anterior, proximo = _vizinhos(fila, gasto.pk) if gasto.pk in fila else (None, None)
    context.update(
        {
            "form": form,
            "form_values": form_values(form),
            "form_errors": form.errors,
            "posicao": fila.index(gasto.pk) + 1 if gasto.pk in fila else None,
            "anterior_url": _revisao_url(filtros, anterior) if anterior else "",
            "proximo_url": _revisao_url(filtros, proximo) if proximo else "",
            "parcelas": parcelas_da_compra(gasto),
            "categorias": Category.objects.order_by("description"),
            "cost_centers": CostCenter.objects.order_by("description"),
        }
    )
    return context


@login_required
@require_http_methods(["GET", "POST"])
def gasto_revisao(request: HttpRequest) -> HttpResponse:
    filtros = _filtros_revisao(request)
    fila = _fila_revisao(filtros)
    gasto_id = parse_int(
        (request.POST if request.method == "POST" else request.GET).get("gasto")
    )

    if request.method == "GET":
        if gasto_id not in fila:
            gasto_id = fila[0] if fila else None
        gasto = (
            Gasto.objects.select_related("cartao", "categoria", "cost_center", "fatura_pdf")
            .filter(pk=gasto_id)
            .first()
            if gasto_id
            else None
        )
        return render(
            request,
            "cartao/gasto_revisao.html",
            _revisao_context(filtros, fila, gasto),
        )

    gasto = get_object_or_404(
        Gasto.objects.select_related("cartao", "categoria", "cost_center", "fatura_pdf"),
        pk=gasto_id,
    )
    # Antes de salvar: a edição pode mudar a descrição que liga as parcelas.
    parcelas = parcelas_da_compra(gasto)
    descricao_salva = gasto.descricao
    form = GastoForm(request.POST, instance=gasto)
    if not form.is_valid():
        messages.error(request, "Corrija os erros do gasto antes de salvar.")
        return render(
            request,
            "cartao/gasto_revisao.html",
            _revisao_context(filtros, fila, gasto, form=form),
            status=400,
        )

    conciliar = request.POST.get("acao") == "conciliar"
    aplicar = request.POST.get("aplicar_parcelas") == "1"
    with transaction.atomic():
        gasto = form.save(commit=False)
        if not gasto.descricao_fatura:
            gasto.descricao_fatura = descricao_salva
        if conciliar:
            gasto.conciliado = True
        gasto.save()
        atualizadas = (
            aplicar_nas_parcelas(gasto, parcelas, conciliar=conciliar)
            if aplicar
            else 0
        )

    mensagem = (
        f"Gasto '{gasto.descricao}' conciliado."
        if conciliar
        else f"Gasto '{gasto.descricao}' salvo."
    )
    if atualizadas:
        if conciliar:
            plural = (
                "parcela conciliada" if atualizadas == 1 else "parcelas conciliadas"
            )
        else:
            plural = (
                "parcela atualizada" if atualizadas == 1 else "parcelas atualizadas"
            )
        mensagem += f" {atualizadas} {plural} da mesma compra."
    messages.success(request, mensagem)
    if not conciliar:
        return redirect(_revisao_url(filtros, gasto.pk))
    # Segue a fila a partir deste gasto, pulando as parcelas conciliadas junto.
    resolvidos = {gasto.pk} | ({p.pk for p in parcelas} if aplicar else set())
    depois = fila[fila.index(gasto.pk) + 1 :] if gasto.pk in fila else []
    proximo = next((pk for pk in depois if pk not in resolvidos), None)
    return redirect(_revisao_url(filtros, proximo))


@login_required
@require_POST
def gasto_delete(request: HttpRequest, pk: int) -> HttpResponse:
    gasto = get_object_or_404(Gasto, pk=pk)
    gasto.delete()
    messages.success(request, "Gasto removido.")
    return redirect(safe_return_to(request, reverse("cartao:gasto_list")))


@login_required
@require_GET
def fatura_pdf_view(request: HttpRequest, pk: int) -> FileResponse:
    fatura_pdf = get_object_or_404(FaturaPdf, pk=pk)
    return FileResponse(
        fatura_pdf.arquivo.open("rb"),
        content_type="application/pdf",
        filename=fatura_pdf.nome_original,
        as_attachment=False,
    )


@login_required
@require_POST
def fatura_pdf_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove o PDF guardado; os gastos importados dele continuam."""
    fatura_pdf = get_object_or_404(FaturaPdf, pk=pk)
    fatura_pdf.delete()
    messages.success(request, f"PDF '{fatura_pdf.nome_original}' removido.")
    fallback = f"{reverse('cartao:fatura_list')}?cartao={fatura_pdf.cartao_id}"
    return redirect(safe_return_to(request, fallback))
