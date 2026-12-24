"""Formulare zum SEPA-Mandat: Mandat von Papier erfassen (Personenseite) und Export (Reiter „SEPA“). Die
Bankverbindung unter „Meine Daten“ nutzt ``apply_forms.MandateForm``."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils import timezone

from .mandates_validation import normalize_bic, normalize_iban


def _date_field(label: str, help_text: str = "") -> forms.DateField:
    widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    return forms.DateField(label=label, widget=widget, help_text=help_text)


class PaperMandateForm(forms.Form):
    account_holder = forms.CharField(label="Kontoinhaber", max_length=200)
    iban = forms.CharField(
        label="IBAN", max_length=50, widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"})
    )
    bic = forms.CharField(
        label="BIC (optional)",
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )
    granted_on = _date_field("Erteilt am", "Datum auf dem unterschriebenen Mandat.")

    def clean_iban(self) -> str:
        return normalize_iban(self.cleaned_data["iban"])

    def clean_bic(self) -> str:
        return normalize_bic(self.cleaned_data["bic"])


class ExportForm(forms.Form):
    on = _date_field("Stichtag", "Mitgliedschaften und SEPA-Mandate, die an diesem Tag laufen.")
    only_mandate = forms.BooleanField(label="Nur Mitglieder mit SEPA-Mandat", required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.initial.setdefault("on", timezone.localdate())
            self.initial.setdefault("only_mandate", True)
