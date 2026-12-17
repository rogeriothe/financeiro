from __future__ import annotations

from django.contrib import admin

from .models import InvestmentMovement, InvestmentType


@admin.register(InvestmentType)
class InvestmentTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "description")
    search_fields = ("name",)


@admin.register(InvestmentMovement)
class InvestmentMovementAdmin(admin.ModelAdmin):
    list_display = ("date", "investment_type", "kind", "account", "amount")
    list_filter = ("kind", "investment_type", "account")
    date_hierarchy = "date"
