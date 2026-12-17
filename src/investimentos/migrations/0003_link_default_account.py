"""Vincula aportes e resgates já registrados à conta padrão (Carteira)."""

from __future__ import annotations

from django.db import migrations


def _link_default(apps, schema_editor):
    Account = apps.get_model("core", "Account")
    InvestmentMovement = apps.get_model("investimentos", "InvestmentMovement")
    InvestmentMovement.objects.filter(
        kind__in=["aporte", "resgate"], account__isnull=True
    ).update(account=Account.objects.get(is_default=True))


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0003_default_account"),
        ("investimentos", "0002_investmentmovement_account"),
    ]

    operations = [
        migrations.RunPython(_link_default, migrations.RunPython.noop),
    ]
