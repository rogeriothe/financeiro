from __future__ import annotations

from django.urls import path

from . import views

app_name = "ativos"

urlpatterns = [
    path("", views.index, name="index"),
    path("create/", views.asset_create, name="asset_create"),
    path("importar-xml/", views.asset_import_xml, name="asset_import_xml"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/edit/", views.asset_edit, name="asset_edit"),
    path("<int:pk>/delete/", views.asset_delete, name="asset_delete"),
    path("<int:pk>/documentos/", views.document_create, name="document_create"),
    path(
        "<int:pk>/documentos/<int:doc_pk>/delete/",
        views.document_delete,
        name="document_delete",
    ),
    path(
        "<int:pk>/documentos/<int:doc_pk>/pdf/",
        views.document_pdf,
        name="document_pdf",
    ),
]
