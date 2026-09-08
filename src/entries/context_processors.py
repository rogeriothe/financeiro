"""Context processors do app de lançamentos."""

from __future__ import annotations

from django.http import HttpRequest

from .models import InboxItem


def inbox_badge(request: HttpRequest) -> dict[str, int]:
    """Quantidade de itens pendentes na Inbox, para o menu principal."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    return {
        "inbox_pending_count": InboxItem.objects.filter(
            status=InboxItem.Status.PENDING
        ).count()
    }
