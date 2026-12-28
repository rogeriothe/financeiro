from __future__ import annotations

from django.contrib import admin

from .models import Asset, AssetDocument


class AssetDocumentInline(admin.TabularInline):
    model = AssetDocument
    extra = 0
    fields = ("kind", "title", "file", "original_filename")


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "brand", "purchase_date", "purchase_value")
    list_filter = ("category",)
    search_fields = ("name", "brand", "model", "serial_number", "store")
    date_hierarchy = "purchase_date"
    inlines = [AssetDocumentInline]
