from __future__ import annotations

from django.contrib import admin

from .models import Cartao, FaturaPdf, Gasto, PagamentoFatura


@admin.register(Cartao)
class CartaoAdmin(admin.ModelAdmin):
    list_display = (
        "nome_apelido",
        "dia_fechamento",
        "dia_vencimento",
        "limite_total",
    )
    search_fields = ("nome_apelido",)


@admin.register(Gasto)
class GastoAdmin(admin.ModelAdmin):
    list_display = (
        "descricao",
        "cartao",
        "categoria",
        "cost_center",
        "data_compra",
        "valor_total",
        "parcela_atual",
        "total_parcelas",
        "conciliado",
    )
    list_filter = (
        "conciliado",
        "cartao",
        "categoria",
        "cost_center",
        "data_compra",
    )
    search_fields = (
        "descricao",
        "cartao__nome_apelido",
        "categoria__description",
        "cost_center__description",
        "observacao",
    )


@admin.register(FaturaPdf)
class FaturaPdfAdmin(admin.ModelAdmin):
    list_display = ("nome_original", "cartao", "tamanho", "created_at")
    list_filter = ("cartao",)
    search_fields = ("nome_original", "sha256")
    readonly_fields = ("sha256", "tamanho", "created_at")


@admin.register(PagamentoFatura)
class PagamentoFaturaAdmin(admin.ModelAdmin):
    list_display = ("cartao", "mes", "ano", "entry", "created_at")
    list_filter = ("cartao",)
