from __future__ import annotations

from django.urls import path

from . import views, views_accounts, views_inbox, views_registers

app_name = "entries"

urlpatterns = [
    path("", views.entry_list, name="list"),
    path("print/", views.entry_print, name="print"),
    path("summary/", views.entry_summary, name="summary"),
    path("quick/", views.entry_quick, name="quick"),
    path("create/", views.entry_create, name="create"),
    path("<int:pk>/edit/", views.entry_edit, name="edit"),
    path("<int:pk>/clone/", views.entry_clone, name="clone"),
    path(
        "<int:pk>/toggle-paid/",
        views.entry_toggle_paid,
        name="toggle_paid",
    ),
    path("<int:pk>/delete/", views.entry_delete, name="delete"),
    path("inbox/", views_inbox.inbox_list, name="inbox_list"),
    path("inbox/merge/", views_inbox.inbox_merge, name="inbox_merge"),
    path("inbox/<int:pk>/", views_inbox.inbox_detail, name="inbox_detail"),
    path("inbox/<int:pk>/import/", views_inbox.inbox_import, name="inbox_import"),
    path("inbox/<int:pk>/link/", views_inbox.inbox_link, name="inbox_link"),
    path("inbox/<int:pk>/discard/", views_inbox.inbox_discard, name="inbox_discard"),
    path("inbox/<int:pk>/reprocess/", views_inbox.inbox_reprocess, name="inbox_reprocess"),
    path("inbox/<int:pk>/draft/", views_inbox.inbox_save_draft, name="inbox_save_draft"),
    path(
        "categorias/",
        views_registers.register_list,
        {"register": views_registers.CATEGORY},
        name="category_list",
    ),
    path(
        "categorias/create/",
        views_registers.register_create,
        {"register": views_registers.CATEGORY},
        name="category_create",
    ),
    path(
        "categorias/<int:pk>/edit/",
        views_registers.register_edit,
        {"register": views_registers.CATEGORY},
        name="category_edit",
    ),
    path(
        "categorias/<int:pk>/delete/",
        views_registers.register_delete,
        {"register": views_registers.CATEGORY},
        name="category_delete",
    ),
    path(
        "centros-de-custo/",
        views_registers.register_list,
        {"register": views_registers.COST_CENTER},
        name="cost_center_list",
    ),
    path(
        "centros-de-custo/create/",
        views_registers.register_create,
        {"register": views_registers.COST_CENTER},
        name="cost_center_create",
    ),
    path(
        "centros-de-custo/<int:pk>/edit/",
        views_registers.register_edit,
        {"register": views_registers.COST_CENTER},
        name="cost_center_edit",
    ),
    path(
        "centros-de-custo/<int:pk>/delete/",
        views_registers.register_delete,
        {"register": views_registers.COST_CENTER},
        name="cost_center_delete",
    ),
    path("contas/", views_accounts.account_list, name="account_list"),
    path("contas/create/", views_accounts.account_create, name="account_create"),
    path("contas/<int:pk>/edit/", views_accounts.account_edit, name="account_edit"),
    path(
        "contas/<int:pk>/delete/",
        views_accounts.account_delete,
        name="account_delete",
    ),
]
