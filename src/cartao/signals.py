from __future__ import annotations

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import FaturaPdf


@receiver(post_delete, sender=FaturaPdf)
def remove_fatura_pdf_file(sender, instance: FaturaPdf, **kwargs) -> None:
    """Apaga o PDF do disco, também quando o cartão é excluído em cascata."""
    if not instance.arquivo:
        return
    storage, name = instance.arquivo.storage, instance.arquivo.name
    transaction.on_commit(lambda: storage.delete(name))
