"""Formulare der Reiter „Tarife“, „Kündigungsregeln“, „SEPA“ und „Einstellungen“."""

from __future__ import annotations

from typing import Any

from django import forms
from django.db.models import Q

from portal.club.models import Department

from . import config
from .models import AgeMode, MembershipSettings, NoticeRule, Tariff

AMOUNT_ATTRS = {"inputmode": "decimal", "autocomplete": "off"}


def read_only(form: forms.BaseForm) -> forms.BaseForm:
    """Formular nur zum Ansehen (Vereinsadministratoren): alle Felder gesperrt."""
    for field in form.fields.values():
        field.disabled = True
    return form


class SettingsForm(forms.Form):
    accepting = forms.BooleanField(
        label="Mitgliedsanträge annehmen",
        required=False,
        help_text="Das Antragsformular „Mitglied werden“ ist über den Link unten ohne Anmeldung erreichbar.",
    )
    age_mode = forms.ChoiceField(
        label="Alter für Tarife",
        choices=AgeMode.choices,
        widget=forms.RadioSelect,
        help_text="„Jahrgang“: das Alter, das die Person im laufenden Jahr erreicht. „Geburtsdatum“: das genaue Alter.",
    )

    @classmethod
    def for_settings(cls, data: Any, settings: MembershipSettings) -> SettingsForm:
        return cls(data, initial={"accepting": settings.accepting, "age_mode": settings.age_mode})


class SepaForm(forms.Form):
    creditor_id = forms.CharField(
        label="Gläubiger-ID",
        required=False,
        max_length=40,
        help_text="Gläubiger-Identifikationsnummer des Vereins, z. B. DE98ZZZ09999999999.",
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )
    mandate_text = forms.CharField(
        label="Mandatstext",
        widget=forms.Textarea(attrs={"rows": 10}),
        help_text="Platzhalter: {Verein}, {Gläubiger-ID} und {Mandatsreferenz}. Der erteilte Text wird beim Mandat "
        "gespeichert.",
    )

    @classmethod
    def for_settings(cls, data: Any, settings: MembershipSettings) -> SepaForm:
        return cls(data, initial={"creditor_id": settings.creditor_id, "mandate_text": settings.mandate_text})

    def clean_creditor_id(self) -> str:
        return config.normalize_creditor_id(self.cleaned_data.get("creditor_id", ""))

    def clean_mandate_text(self) -> str:
        text: str = self.cleaned_data.get("mandate_text", "")
        config.validate_mandate_text(text)
        return text


class NoticeRuleForm(forms.ModelForm):
    layout = (("months", "period"),)

    class Meta:
        model = NoticeRule
        fields = ("months", "period", "text")
        widgets = {
            "months": forms.NumberInput(attrs={"min": 0, "max": 24}),
            "text": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "months": "0 bis 24 Monate nach Eingang der Kündigung.",
            "period": "Der Austritt wirkt zum ersten solchen Termin nach Ablauf der Frist.",
            "text": "Erscheint beim Austritt und im Antragsformular, z. B. „Kündigung mit drei Monaten Frist zum "
            "Quartalsende.“",
        }


class TariffForm(forms.ModelForm):
    layout = (("amount", "interval"), ("min_age", "max_age"))

    department = forms.ModelChoiceField(
        label="Gilt für",
        queryset=Department.objects.none(),
        required=False,
        empty_label="Verein (Vereinstarif)",
        help_text="Abteilungstarife gelten zusätzlich zum Vereinstarif.",
    )

    class Meta:
        model = Tariff
        fields = ("department", "name", "amount", "interval", "min_age", "max_age", "is_active", "position")
        widgets = {"amount": forms.TextInput(attrs=AMOUNT_ATTRS)}
        localized_fields = ("amount",)
        labels = {"amount": "Betrag in €"}
        help_texts = {
            "is_active": "Nur aktive Tarife lassen sich wählen; bestehende Zuordnungen bleiben.",
            "position": "Kleinere Zahlen stehen weiter oben.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        current = self.instance.department_id
        field: Any = self.fields["department"]
        field.queryset = Department.objects.filter(Q(is_active=True) | Q(pk=current)).order_by("position", "name")
        self.fields["position"].required = False

    def clean_position(self) -> int:
        value = self.cleaned_data.get("position")
        return 0 if value is None else int(value)
