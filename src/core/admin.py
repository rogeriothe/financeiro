from __future__ import annotations

from django.contrib import admin

from .models import Account, Category


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("description",)
    search_fields = ("description",)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("name", "bank", "initial_balance", "is_default")
    search_fields = ("name", "bank")
    actions = None  # a exclusão em massa ignoraria a proteção da conta padrão

    def has_delete_permission(self, request, obj=None) -> bool:
        if obj is not None and obj.is_default:
            return False
        return super().has_delete_permission(request, obj)
