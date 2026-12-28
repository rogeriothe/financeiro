"""Lançamentos e gastos sem centro de custo passam a "-- definir depois --"."""

from django.db import migrations

FALLBACK_LABEL = "-- definir depois --"


def preencher(apps, schema_editor):
    Category = apps.get_model("core", "Category")
    CostCenter = apps.get_model("entries", "CostCenter")
    Entry = apps.get_model("entries", "Entry")
    Gasto = apps.get_model("cartao", "Gasto")
    InboxItem = apps.get_model("entries", "InboxItem")

    sem_centro = [
        Entry.objects.filter(cost_center__isnull=True),
        Gasto.objects.filter(cost_center__isnull=True),
        InboxItem.objects.filter(status="pending", cost_center__isnull=True),
    ]
    if any(queryset.exists() for queryset in sem_centro):
        centro, _ = CostCenter.objects.get_or_create(description=FALLBACK_LABEL)
        for queryset in sem_centro:
            queryset.update(cost_center=centro)

    sem_categoria = InboxItem.objects.filter(status="pending", category__isnull=True)
    if sem_categoria.exists():
        categoria, _ = Category.objects.get_or_create(description=FALLBACK_LABEL)
        sem_categoria.update(category=categoria)


class Migration(migrations.Migration):
    dependencies = [
        ("cartao", "0005_gasto_descricao_fatura"),
        ("core", "0003_default_account"),
        ("entries", "0009_inbox_merge_and_attachments"),
    ]

    operations = [
        migrations.RunPython(preencher, migrations.RunPython.noop),
    ]
