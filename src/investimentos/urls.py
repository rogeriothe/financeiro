from __future__ import annotations

from django.urls import path

from . import views

app_name = "investimentos"

urlpatterns = [
    path("", views.index, name="index"),
    path("tipos/create/", views.tipo_create, name="tipo_create"),
    path("tipos/<int:pk>/edit/", views.tipo_edit, name="tipo_edit"),
    path("tipos/<int:pk>/delete/", views.tipo_delete, name="tipo_delete"),
    path("movs/create/", views.mov_create, name="mov_create"),
    path("movs/<int:pk>/edit/", views.mov_edit, name="mov_edit"),
    path("movs/<int:pk>/delete/", views.mov_delete, name="mov_delete"),
]
