from __future__ import annotations

from django.db import migrations


def _create_default(apps, schema_editor):
    Account = apps.get_model("core", "Account")
    Account.objects.get_or_create(is_default=True, defaults={"name": "Carteira"})


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_account"),
    ]

    operations = [
        migrations.RunPython(_create_default, migrations.RunPython.noop),
    ]
