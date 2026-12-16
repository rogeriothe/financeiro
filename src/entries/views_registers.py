"""Cadastros de apoio dos lançamentos: categorias e centros de custo.

Os dois têm só a descrição, então compartilham as mesmas views e o template.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Model, ProtectedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.models import Category
from core.web import form_values

from .models import CostCenter


@dataclass(frozen=True)
class Register:
    model: type[Model]
    url_prefix: str
    title: str
    singular: str
    new_label: str
    icon: str
    placeholder: str

    def url(self, action: str, *args: Any) -> str:
        return reverse(f"entries:{self.url_prefix}_{action}", args=args)

    def form(self, *args: Any, **kwargs: Any) -> forms.ModelForm:
        form_class = forms.modelform_factory(
            self.model,
            fields=["description"],
            error_messages={
                "description": {"unique": "Já existe um cadastro com esta descrição."}
            },
        )
        return form_class(*args, **kwargs)


CATEGORY = Register(
    model=Category,
    url_prefix="category",
    title="Categorias",
    singular="categoria",
    new_label="Nova categoria",
    icon="bi-tags",
    placeholder="Ex.: Alimentação",
)
COST_CENTER = Register(
    model=CostCenter,
    url_prefix="cost_center",
    title="Centros de custo",
    singular="centro de custo",
    new_label="Novo centro de custo",
    icon="bi-diagram-3",
    placeholder="Ex.: Casa",
)


def _render(
    request: HttpRequest,
    register: Register,
    *,
    form: forms.ModelForm | None = None,
    editing: Model | None = None,
) -> HttpResponse:
    failed = form is not None
    if form is None:
        form = register.form(instance=editing)
    items = list(
        register.model.objects.annotate(
            entries_count=Count("entries", distinct=True),
            gastos_count=Count("gastos_cartao", distinct=True),
        ).order_by("description")
    )
    for item in items:
        item.edit_url = register.url("edit", item.pk)
        item.delete_url = register.url("delete", item.pk)
        item.in_use = bool(item.entries_count or item.gastos_count)
    context = {
        "register": register,
        "items": items,
        "editing": editing,
        "list_url": register.url("list"),
        "form_action": register.url("edit", editing.pk)
        if editing
        else register.url("create"),
        "form_values": form_values(form),
        "form_errors": form.errors,
        "form_visible": failed or editing is not None or "novo" in request.GET,
        "max_length": register.model._meta.get_field("description").max_length,
    }
    return render(
        request, "entries/register_list.html", context, status=400 if failed else 200
    )


def _save(
    request: HttpRequest, register: Register, editing: Model | None = None
) -> HttpResponse:
    form = register.form(request.POST, instance=editing)
    if form.is_valid():
        item = form.save()
        messages.success(request, f"Cadastro '{item.description}' salvo.")
        return redirect(register.url("list"))
    messages.error(request, "Corrija os erros antes de salvar.")
    return _render(request, register, form=form, editing=editing)


@login_required
@require_GET
def register_list(request: HttpRequest, register: Register) -> HttpResponse:
    return _render(request, register)


@login_required
@require_POST
def register_create(request: HttpRequest, register: Register) -> HttpResponse:
    return _save(request, register)


@login_required
@require_http_methods(["GET", "POST"])
def register_edit(request: HttpRequest, register: Register, pk: int) -> HttpResponse:
    item = get_object_or_404(register.model, pk=pk)
    if request.method == "POST":
        return _save(request, register, item)
    return _render(request, register, editing=item)


@login_required
@require_POST
def register_delete(request: HttpRequest, register: Register, pk: int) -> HttpResponse:
    item = get_object_or_404(register.model, pk=pk)
    try:
        item.delete()
    except ProtectedError:
        messages.error(
            request,
            f"Não é possível excluir '{item.description}': "
            "há lançamentos ou gastos de cartão vinculados.",
        )
    else:
        messages.success(request, f"Cadastro '{item.description}' removido.")
    return redirect(register.url("list"))
