from __future__ import annotations

from django import forms
from django.core.files.uploadedfile import UploadedFile

from .models import Asset, AssetDocument

# O nginx aceita até 20 MB por requisição.
MAX_DOCUMENT_SIZE = 15 * 1024 * 1024


class AssetForm(forms.ModelForm):
    class Meta:
        model = Asset
        fields = [
            "name",
            "category",
            "brand",
            "model",
            "serial_number",
            "store",
            "purchase_date",
            "purchase_value",
            "warranty_months",
            "extended_warranty_months",
            "notes",
        ]
        error_messages = {
            "name": {"required": "Informe o nome do ativo."},
            "category": {"invalid_choice": "Selecione uma categoria válida."},
            "purchase_date": {
                "required": "Informe a data da compra.",
                "invalid": "Informe uma data de compra válida.",
            },
            "purchase_value": {
                "invalid": "Informe um valor pago válido.",
                "min_value": "O valor pago não pode ser negativo.",
            },
            "warranty_months": {
                "invalid": "Informe a garantia em meses.",
                "min_value": "A garantia não pode ser negativa.",
            },
            "extended_warranty_months": {
                "invalid": "Informe a garantia estendida em meses.",
                "min_value": "A garantia estendida não pode ser negativa.",
            },
        }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Garantia em branco vale zero (sem garantia).
        for name in ("warranty_months", "extended_warranty_months"):
            self.fields[name].required = False

    def clean_warranty_months(self) -> int:
        return self.cleaned_data.get("warranty_months") or 0

    def clean_extended_warranty_months(self) -> int:
        return self.cleaned_data.get("extended_warranty_months") or 0


class AssetDocumentForm(forms.ModelForm):
    class Meta:
        model = AssetDocument
        fields = ["kind", "title", "file"]
        error_messages = {
            "kind": {"invalid_choice": "Selecione um tipo de documento válido."},
            "file": {"required": "Selecione um arquivo para enviar."},
        }

    def clean_file(self) -> UploadedFile:
        upload = self.cleaned_data["file"]
        if upload.size > MAX_DOCUMENT_SIZE:
            raise forms.ValidationError(f"O arquivo '{upload.name}' passa de 15 MB.")
        return upload

    def save(self, commit: bool = True) -> AssetDocument:
        upload = self.cleaned_data["file"]
        self.instance.original_filename = upload.name[:255]
        return super().save(commit)
