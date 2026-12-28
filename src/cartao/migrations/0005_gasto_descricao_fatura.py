from django.db import migrations, models
from django.db.models import F


def preencher_descricao_fatura(apps, schema_editor):
    Gasto = apps.get_model("cartao", "Gasto")
    Gasto.objects.filter(descricao_fatura="").update(descricao_fatura=F("descricao"))


class Migration(migrations.Migration):

    dependencies = [
        ("cartao", "0004_gasto_conciliado"),
    ]

    operations = [
        migrations.AddField(
            model_name="gasto",
            name="descricao_fatura",
            field=models.CharField(
                blank=True,
                default="",
                max_length=255,
                verbose_name="Descrição na fatura",
            ),
        ),
        migrations.RunPython(preencher_descricao_fatura, migrations.RunPython.noop),
    ]
