from __future__ import annotations

from django.contrib import admin

from .models import CostCenter, Entry, InboxAttachment, InboxItem


@admin.register(CostCenter)
class CostCenterAdmin(admin.ModelAdmin):
    list_display = ("description",)
    search_fields = ("description",)


@admin.register(Entry)
class EntryAdmin(admin.ModelAdmin):
    list_display = (
        "description",
        "category",
        "cost_center",
        "due_date",
        "original_value",
        "received_value",
        "payment_date",
    )
    list_filter = ("category", "cost_center", "payment_date")
    search_fields = ("description", "category__description", "cost_center__description")


class InboxAttachmentInline(admin.TabularInline):
    model = InboxAttachment
    fk_name = "inbox_item"
    extra = 0
    readonly_fields = ("created_at", "source_inbox_item")
    fields = ("file", "original_filename", "mime_type", "role", "source_inbox_item", "created_at")


@admin.register(InboxItem)
class InboxItemAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "source",
        "status",
        "ai_status",
        "description",
        "amount",
        "transaction_date",
        "created_at",
        "imported_at",
    )
    list_filter = ("source", "status", "ai_status", "attachment_role", "created_at")
    search_fields = ("description", "recipient_name", "original_text", "original_filename")
    date_hierarchy = "received_at"
    readonly_fields = (
        "created_at",
        "updated_at",
        "imported_at",
        "ai_processed_at",
        "ai_raw_result",
        "telegram_user_id",
        "telegram_chat_id",
        "telegram_message_id",
        "merged_into",
    )
    autocomplete_fields = ()
    raw_id_fields = ("imported_entry", "merged_into")
    inlines = (InboxAttachmentInline,)
