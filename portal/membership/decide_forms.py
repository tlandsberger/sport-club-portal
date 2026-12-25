"""Formular „Mitgliedsantrag entscheiden“: je beantragter Mitgliedschaft Annehmen (mit Eintritt und Tarif) oder
Ablehnen (mit Begründung), beim Zusammenführen je abweichendem Feld „gespeicherten Wert behalten“ oder „aus dem
Antrag übernehmen“. Geprüft wird im Service (``services.decide``)."""

from __future__ import annotations

from datetime import date
from typing import Any

from django import forms
from django.db.models import Q

from .models import MembershipRequest, RequestItem, Tariff
from .services import FieldRow

ACCEPT, REJECT = "accept", "reject"
KEEP, TAKE = "keep", "take"


class TariffChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj: Tariff) -> str:
        return f"{obj.name} ({obj.amount:.2f} €, {obj.get_interval_display()})"


def _item_label(item: RequestItem) -> str:
    return "Verein" if item.department is None else f"Abteilung {item.department.name}"


def _show(value: Any) -> str:
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    return str(value)


class DecideForm(forms.Form):
    target = forms.CharField(required=False, widget=forms.HiddenInput)
    guardian_target = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(
        self,
        data: Any = None,
        *,
        found: MembershipRequest,
        items: list[RequestItem],
        rows: list[FieldRow],
        today: date,
        initial: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(data, initial=initial)
        self.found = found
        self.request_items = items
        self.groups: list[tuple[RequestItem, list[forms.BoundField]]] = []
        date_widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        for item in items:
            prefix = f"item-{item.pk}-"
            label = _item_label(item)
            self.fields[f"{prefix}decision"] = forms.ChoiceField(
                label=f"Entscheidung ({label})",
                choices=[(ACCEPT, "Annehmen"), (REJECT, "Ablehnen")],
                widget=forms.RadioSelect,
                initial=ACCEPT,
            )
            self.fields[f"{prefix}joined_on"] = forms.DateField(
                label="Eintritt", required=False, widget=date_widget, initial=today, help_text="Beim Annehmen."
            )
            tariffs = Tariff.objects.filter(department=item.department).filter(Q(is_active=True) | Q(pk=item.tariff_id))
            self.fields[f"{prefix}tariff"] = TariffChoice(
                label="Tarif", queryset=tariffs, required=False, initial=item.tariff_id, empty_label=None
            )
            self.fields[f"{prefix}reason"] = forms.CharField(
                label="Begründung",
                required=False,
                widget=forms.Textarea(attrs={"rows": 2}),
                help_text="Beim Ablehnen; steht in der Mail an die Antragsteller.",
            )
            names = ("decision", "joined_on", "tariff", "reason")
            self.groups.append((item, [self[f"{prefix}{name}"] for name in names]))
        self.choice_rows = [row for row in rows if row.choice]
        for row in self.choice_rows:
            self.fields[f"field-{row.name}"] = forms.ChoiceField(
                label=row.label,
                choices=[(KEEP, f"Behalten: {_show(row.stored)}"), (TAKE, f"Aus dem Antrag: {_show(row.applied)}")],
                widget=forms.RadioSelect,
                initial=KEEP,
                required=False,
            )
        self.field_groups = [self[f"field-{row.name}"] for row in self.choice_rows]

    def decisions(self) -> dict[int, tuple[bool, date | None, Tariff | None, str]]:
        """Entscheidungen für ``services.decide``."""
        data = self.cleaned_data
        result = {}
        for item in self.request_items:
            prefix = f"item-{item.pk}-"
            accept = data[f"{prefix}decision"] == ACCEPT
            result[item.pk] = (accept, data[f"{prefix}joined_on"], data[f"{prefix}tariff"], data[f"{prefix}reason"])
        return result

    def field_choices(self) -> dict[str, str]:
        return {row.name: self.cleaned_data[f"field-{row.name}"] or KEEP for row in self.choice_rows}
