from django.contrib.auth.decorators import login_required
from django.shortcuts import render


@login_required
def tarefas_board_view(request):
    return render(request, "tarefas/tarefas_board.html")
