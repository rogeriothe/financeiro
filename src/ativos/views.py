from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.web import build_querystring, pagination_links, safe_return_to

from .forms import AssetDocumentForm, AssetForm
from .models import (
    Asset,
    AssetCategory,
    AssetDocument,
    DocumentKind,
    WarrantyStatus,
)
from .services.fiscal import FiscalType, InvalidXML, read_purchase, render_pdf

PAGE_SIZE = 20

logger = logging.getLogger(__name__)


def _asset_data(asset: Asset) -> dict[str, Any]:
    """Valores do ativo para preencher o modal de edição."""
    return {
        "id": asset.pk,
        "name": asset.name,
        "category": asset.category,
        "brand": asset.brand,
        "model": asset.model,
        "serial_number": asset.serial_number,
        "store": asset.store,
        "purchase_date": asset.purchase_date.isoformat(),
        "purchase_value": (
            "" if asset.purchase_value is None else str(asset.purchase_value)
        ),
        "warranty_months": asset.warranty_months,
        "extended_warranty_months": asset.extended_warranty_months,
        "notes": asset.notes,
    }


def _form_context() -> dict[str, Any]:
    return {
        "category_choices": AssetCategory.choices,
        "document_kind_choices": DocumentKind.choices,
    }


def _report_errors(request: HttpRequest, form) -> None:
    for errors in form.errors.values():
        messages.error(request, errors[0])


def _document_forms(
    request: HttpRequest, kind: str, title: str = ""
) -> list[AssetDocumentForm]:
    uploads = request.FILES.getlist("files")
    # Com vários arquivos, cada um fica com o próprio nome como título.
    title = title if len(uploads) == 1 else ""
    return [
        AssetDocumentForm({"kind": kind, "title": title}, {"file": upload})
        for upload in uploads
    ]


def _save_documents(asset: Asset, forms: list[AssetDocumentForm]) -> None:
    for form in forms:
        form.instance.asset = asset
        form.save()


@login_required
@require_GET
def index(request: HttpRequest) -> HttpResponse:
    search = request.GET.get("q", "").strip()
    category = request.GET.get("categoria", "")
    status = request.GET.get("garantia", "")
    if category not in AssetCategory.values:
        category = ""
    if status not in WarrantyStatus.values:
        status = ""

    all_assets = list(Asset.objects.annotate(documents_count=Count("documents")))
    assets = all_assets
    if search:
        matches = set(
            Asset.objects.filter(
                Q(name__icontains=search)
                | Q(brand__icontains=search)
                | Q(model__icontains=search)
                | Q(serial_number__icontains=search)
                | Q(store__icontains=search)
            ).values_list("pk", flat=True)
        )
        assets = [asset for asset in assets if asset.pk in matches]
    if category:
        assets = [asset for asset in assets if asset.category == category]
    if status:
        assets = [asset for asset in assets if asset.warranty_status == status]

    page_obj = Paginator(assets, PAGE_SIZE).get_page(request.GET.get("page"))
    filters = {"q": search, "categoria": category, "garantia": status}
    index_url = reverse("ativos:index")
    query = build_querystring(**filters, page=page_obj.number)

    statuses = [asset.warranty_status for asset in all_assets]
    return render(
        request,
        "ativos/index.html",
        {
            **_form_context(),
            "page_obj": page_obj,
            "pagination_links": pagination_links(page_obj, **filters),
            "search_query": search,
            "selected_category": category,
            "selected_status": status,
            "status_choices": WarrantyStatus.choices,
            "filtered_count": len(assets),
            "total_assets": len(all_assets),
            "total_value": sum(
                (asset.purchase_value or Decimal("0") for asset in all_assets),
                Decimal("0"),
            ),
            "active_count": statuses.count(WarrantyStatus.ACTIVE),
            "expiring_count": statuses.count(WarrantyStatus.EXPIRING),
            "assets_map": {asset.pk: _asset_data(asset) for asset in page_obj},
            "current_url": f"{index_url}?{query}",
        },
    )


@login_required
@require_GET
def detail(request: HttpRequest, pk: int) -> HttpResponse:
    asset = get_object_or_404(Asset, pk=pk)
    return render(
        request,
        "ativos/detail.html",
        {
            **_form_context(),
            "asset": asset,
            "documents": asset.documents.all(),
            "assets_map": {asset.pk: _asset_data(asset)},
            "current_url": reverse("ativos:detail", args=[asset.pk]),
        },
    )


@login_required
@require_POST
def asset_create(request: HttpRequest) -> HttpResponse:
    form = AssetForm(request.POST)
    documents = _document_forms(request, request.POST.get("documents_kind", ""))
    invalid = [doc for doc in documents if not doc.is_valid()]
    if not form.is_valid() or invalid:
        _report_errors(request, form)
        for doc in invalid:
            _report_errors(request, doc)
        return redirect(safe_return_to(request, reverse("ativos:index")))

    with transaction.atomic():
        asset = form.save()
        _save_documents(asset, documents)
    messages.success(request, f"Ativo '{asset.name}' cadastrado com sucesso.")
    return redirect("ativos:detail", pk=asset.pk)


@login_required
@require_POST
def asset_import_xml(request: HttpRequest) -> HttpResponse:
    """Cadastra o ativo a partir do XML da nota e anexa a nota a ele."""
    index_url = reverse("ativos:index")
    document = AssetDocumentForm(
        {"kind": DocumentKind.NOTA_FISCAL, "title": ""}, request.FILES
    )
    upload = request.FILES.get("file")
    if upload is None:
        messages.error(request, "Selecione o XML da nota fiscal.")
        return redirect(index_url)
    if not upload.name.lower().endswith(".xml"):
        messages.error(request, f"'{upload.name}' não é um arquivo XML.")
        return redirect(index_url)
    if not document.is_valid():
        _report_errors(request, document)
        return redirect(index_url)
    data = upload.read()
    upload.seek(0)
    purchase = read_purchase(data)
    if purchase is None:
        messages.error(
            request, f"'{upload.name}' não é uma NF-e, NFC-e ou NFS-e reconhecida."
        )
        return redirect(index_url)

    existing = AssetDocument.objects.filter(fiscal_key=purchase.document.key).first()
    if existing:
        messages.warning(
            request,
            f"Esta nota já está anexada ao ativo '{existing.asset.name}'.",
        )
        return redirect("ativos:detail", pk=existing.asset_id)

    form = AssetForm(
        {
            "name": purchase.name,
            "category": (
                AssetCategory.OUTRO
                if purchase.document.type == FiscalType.NFSE
                else AssetCategory.ELETRODOMESTICO
            ),
            "store": purchase.store,
            "purchase_date": purchase.purchase_date or timezone.localdate(),
            "purchase_value": purchase.value if purchase.value is not None else "",
            "warranty_months": purchase.warranty_months,
            "extended_warranty_months": 0,
            "notes": purchase.notes,
        }
    )
    if not form.is_valid():
        _report_errors(request, form)
        return redirect(index_url)
    with transaction.atomic():
        asset = form.save()
        _save_documents(asset, [document])
    messages.success(
        request,
        f"Ativo '{asset.name}' cadastrado pela {purchase.document.label}. "
        "Confira a categoria e os demais dados.",
    )
    return redirect("ativos:detail", pk=asset.pk)


@login_required
@require_POST
def asset_edit(request: HttpRequest, pk: int) -> HttpResponse:
    asset = get_object_or_404(Asset, pk=pk)
    form = AssetForm(request.POST, instance=asset)
    if form.is_valid():
        form.save()
        messages.success(request, f"Ativo '{asset.name}' atualizado.")
    else:
        _report_errors(request, form)
    return redirect(safe_return_to(request, reverse("ativos:detail", args=[pk])))


@login_required
@require_POST
def asset_delete(request: HttpRequest, pk: int) -> HttpResponse:
    asset = get_object_or_404(Asset, pk=pk)
    asset.delete()
    messages.success(request, f"Ativo '{asset.name}' removido.")
    return redirect("ativos:index")


@login_required
@require_POST
def document_create(request: HttpRequest, pk: int) -> HttpResponse:
    asset = get_object_or_404(Asset, pk=pk)
    documents = _document_forms(
        request, request.POST.get("kind", ""), request.POST.get("title", "").strip()
    )
    if not documents:
        messages.error(request, "Selecione um arquivo para enviar.")
    elif invalid := [doc for doc in documents if not doc.is_valid()]:
        for doc in invalid:
            _report_errors(request, doc)
    else:
        with transaction.atomic():
            _save_documents(asset, documents)
        count = len(documents)
        messages.success(
            request,
            "Documento anexado." if count == 1 else f"{count} documentos anexados.",
        )
    return redirect("ativos:detail", pk=asset.pk)


@login_required
@require_POST
def document_delete(request: HttpRequest, pk: int, doc_pk: int) -> HttpResponse:
    document = get_object_or_404(AssetDocument, pk=doc_pk, asset_id=pk)
    document.delete()
    messages.success(request, "Documento removido.")
    return redirect("ativos:detail", pk=pk)


@login_required
@require_GET
def document_pdf(request: HttpRequest, pk: int, doc_pk: int) -> HttpResponse:
    """Mostra o XML da nota fiscal como DANFE, DANFCe ou DANFSE."""
    document = get_object_or_404(AssetDocument, pk=doc_pk, asset_id=pk)
    if not document.is_fiscal:
        raise Http404("Este documento não é uma nota fiscal.")
    with document.file.open("rb") as handle:
        data = handle.read()
    try:
        pdf = render_pdf(data, document.fiscal_type)
    except (InvalidXML, ValueError, KeyError, AttributeError, TypeError) as exc:
        # A biblioteca não valida o XML: campo obrigatório ausente vira exceção.
        logger.warning("PDF da nota %s falhou: %s", document.pk, exc)
        raise Http404("Não foi possível gerar o PDF desta nota.") from exc
    response = HttpResponse(pdf, content_type="application/pdf")
    filename = f"{document.fiscal_type}-{document.fiscal_key}.pdf"
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response
