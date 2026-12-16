from __future__ import annotations

from django.urls import path

from . import views, views_inbox

app_name = "entries"

urlpatterns = [
    path("", views.entry_list, name="list"),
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
    path("inbox/<int:pk>/", views_inbox.inbox_detail, name="inbox_detail"),
    path("inbox/<int:pk>/import/", views_inbox.inbox_import, name="inbox_import"),
    path("inbox/<int:pk>/link/", views_inbox.inbox_link, name="inbox_link"),
    path("inbox/<int:pk>/discard/", views_inbox.inbox_discard, name="inbox_discard"),
    path("inbox/<int:pk>/reprocess/", views_inbox.inbox_reprocess, name="inbox_reprocess"),
    path("inbox/<int:pk>/draft/", views_inbox.inbox_save_draft, name="inbox_save_draft"),
]
