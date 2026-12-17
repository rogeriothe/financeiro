"""Cadastro de contas (menu Finanças)."""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import ProtectedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.models import Account
from core.web import form_values


class AccountForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = ["name", "bank", "initial_balance"]
        error_messages = {
            "name": {"required": "Informe o nome da conta."},
            "initial_balance": {
                "required": "Informe o saldo inicial (use 0 se não houver).",
                "invalid": "Informe um saldo inicial válido.",
            },
        }

    def clean_name(self) -> str:
        name = self.cleaned_data["name"]
        duplicated = Account.objects.filter(name__iexact=name).exclude(
            pk=self.instance.pk
        )
        if duplicated.exists():
            raise forms.ValidationError(f"Já existe uma conta chamada '{name}'.")
        return name


def _render(
    request: HttpRequest,
    *,
    form: AccountForm | None = None,
    editing: Account | None = None,
) -> HttpResponse:
    failed = form is not None
    if form is None:
        form = AccountForm(instance=editing)
    context = {
        "accounts": list(Account.objects.with_totals()),
        "editing": editing,
        "form_action": reverse("entries:account_edit", args=[editing.pk])
        if editing
        else reverse("entries:account_create"),
        "form_values": form_values(form),
        "form_errors": form.errors,
        "form_visible": failed or editing is not None or "novo" in request.GET,
    }
    return render(
        request, "entries/account_list.html", context, status=400 if failed else 200
    )


def _save(request: HttpRequest, editing: Account | None = None) -> HttpResponse:
    form = AccountForm(request.POST, instance=editing)
    if form.is_valid():
        account = form.save()
        messages.success(request, f"Conta '{account.name}' salva.")
        return redirect("entries:account_list")
    messages.error(request, "Corrija os erros antes de salvar.")
    return _render(request, form=form, editing=editing)


@login_required
@require_GET
def account_list(request: HttpRequest) -> HttpResponse:
    return _render(request)


@login_required
@require_POST
def account_create(request: HttpRequest) -> HttpResponse:
    return _save(request)


@login_required
@require_http_methods(["GET", "POST"])
def account_edit(request: HttpRequest, pk: int) -> HttpResponse:
    account = get_object_or_404(Account, pk=pk)
    if request.method == "POST":
        return _save(request, account)
    return _render(request, editing=account)


@login_required
@require_POST
def account_delete(request: HttpRequest, pk: int) -> HttpResponse:
    account = get_object_or_404(Account, pk=pk)
    if account.is_default:
        messages.error(request, "A conta padrão não pode ser excluída.")
        return redirect("entries:account_list")
    try:
        account.delete()
    except ProtectedError:
        messages.error(
            request,
            f"Não é possível excluir '{account.name}': "
            "há movimentações de investimento vinculadas.",
        )
    else:
        messages.success(request, f"Conta '{account.name}' removida.")
    return redirect("entries:account_list")
