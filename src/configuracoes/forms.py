from __future__ import annotations

from django import forms

from .anonimizacao import MIN_LENGTH
from .models import DadoPessoal


class DadoPessoalForm(forms.ModelForm):
    class Meta:
        model = DadoPessoal
        fields = ["descricao", "valor"]
        widgets = {
            "descricao": forms.TextInput(
                attrs={"class": "form-control form-control-sm", "placeholder": "Ex.: CPF"}
            ),
            "valor": forms.TextInput(
                attrs={
                    "class": "form-control form-control-sm",
                    "placeholder": "Ex.: 123.456.789-00",
                }
            ),
        }
        error_messages = {
            "valor": {"unique": "Este valor já está cadastrado."},
        }

    def clean_valor(self) -> str:
        valor = " ".join(self.cleaned_data["valor"].split())
        if len(valor) < MIN_LENGTH:
            raise forms.ValidationError(
                f"Informe ao menos {MIN_LENGTH} caracteres para não apagar "
                "trechos comuns do documento."
            )
        return valor
