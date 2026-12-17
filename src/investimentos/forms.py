from __future__ import annotations

from decimal import Decimal

from django import forms

from .models import InvestmentMovement, InvestmentType, MovementKind


class InvestmentTypeForm(forms.ModelForm):
    class Meta:
        model = InvestmentType
        fields = ["name", "description"]
        error_messages = {
            "name": {"required": "Informe o nome do tipo de investimento."}
        }

    def clean_name(self) -> str:
        name = self.cleaned_data["name"]
        duplicated = InvestmentType.objects.filter(name__iexact=name).exclude(
            pk=self.instance.pk
        )
        if duplicated.exists():
            raise forms.ValidationError(
                f"Já existe um tipo de investimento chamado '{name}'."
            )
        return name


class InvestmentMovementForm(forms.ModelForm):
    # Nome do campo usado pela tela.
    investment_type_id = forms.ModelChoiceField(
        queryset=InvestmentType.objects.all(),
        error_messages={
            "required": "Selecione um tipo de investimento válido.",
            "invalid_choice": "Selecione um tipo de investimento válido.",
        },
    )

    class Meta:
        model = InvestmentMovement
        fields = ["account", "kind", "date", "amount", "notes"]
        error_messages = {
            "account": {"invalid_choice": "Selecione uma conta válida."},
            "kind": {
                "required": "Selecione uma operação válida.",
                "invalid_choice": "Selecione uma operação válida.",
            },
            "date": {
                "required": "Informe uma data válida.",
                "invalid": "Informe uma data válida.",
            },
            "amount": {"required": "Informe um valor diferente de zero."},
        }

    def clean_amount(self) -> Decimal:
        amount = self.cleaned_data["amount"]
        if amount == 0:
            raise forms.ValidationError("Informe um valor diferente de zero.")
        return amount

    def clean(self) -> dict[str, object]:
        cleaned = super().clean()
        # Só rendimento aceita valor negativo (desvalorização).
        if cleaned.get("amount") and cleaned.get("kind") != MovementKind.RENDIMENTO:
            cleaned["amount"] = abs(cleaned["amount"])
        return cleaned

    def save(self, commit: bool = True) -> InvestmentMovement:
        self.instance.investment_type = self.cleaned_data["investment_type_id"]
        return super().save(commit)
