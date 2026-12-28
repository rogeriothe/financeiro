from django.db import migrations, models


def fill_fiscal_type(apps, schema_editor):
    """Notas anexadas antes: o modelo (55 ou 65) está nas posições 21-22 da chave."""
    document_model = apps.get_model("ativos", "AssetDocument")
    for document in document_model.objects.exclude(fiscal_key=""):
        document.fiscal_type = "nfce" if document.fiscal_key[20:22] == "65" else "nfe"
        document.save(update_fields=["fiscal_type"])


class Migration(migrations.Migration):
    dependencies = [
        ("ativos", "0002_documento_xml_nfe"),
    ]

    operations = [
        migrations.RenameField(
            model_name="assetdocument",
            old_name="nfe_key",
            new_name="fiscal_key",
        ),
        migrations.AlterField(
            model_name="assetdocument",
            name="fiscal_key",
            field=models.CharField(
                blank=True, max_length=50, verbose_name="Chave de acesso"
            ),
        ),
        migrations.AddField(
            model_name="assetdocument",
            name="fiscal_type",
            field=models.CharField(
                blank=True,
                choices=[("nfe", "NF-e"), ("nfce", "NFC-e"), ("nfse", "NFS-e")],
                max_length=10,
                verbose_name="Tipo de nota fiscal",
            ),
        ),
        migrations.RunPython(fill_fiscal_type, migrations.RunPython.noop),
    ]
