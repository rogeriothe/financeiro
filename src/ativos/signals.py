from __future__ import annotations

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import AssetDocument


@receiver(post_delete, sender=AssetDocument)
def remove_document_file(sender, instance: AssetDocument, **kwargs) -> None:
    """Apaga o arquivo do disco, também quando o ativo é excluído em cascata."""
    if not instance.file:
        return
    storage, name = instance.file.storage, instance.file.name
    transaction.on_commit(lambda: storage.delete(name))
