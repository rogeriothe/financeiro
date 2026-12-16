from __future__ import annotations

from django.urls import path

from . import views

app_name = "configuracoes"

urlpatterns = [
    path("", views.index, name="index"),
    path("ia/", views.save_ai, name="ia"),
    path("telegram/", views.save_telegram, name="telegram"),
    path("telegram/test/", views.run_telegram_test, name="telegram_test"),
    path("tarefas/", views.task_list, name="tarefas"),
    path("tarefas/mode/", views.save_task_mode, name="tarefas_mode"),
    path("tarefas/<int:pk>/", views.task_detail, name="tarefa_detail"),
]
