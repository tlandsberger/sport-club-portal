"""Formulare zum Austritt: „Austritt eintragen“ und „Datum ändern“ (Vereinsleitung)."""

from __future__ import annotations

from django import forms
from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department
from portal.people.models import Person


def _date_field(label: str, help_text: str = "") -> forms.DateField:
    widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    return forms.DateField(label=label, widget=widget, help_text=help_text)


class PersonChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj: Person) -> str:
        return obj.display_name


class EnterResignationForm(forms.Form):
    """Austritt eintragen (z. B. schriftlich eingegangen): Person mit laufender Vereinsmitgliedschaft, Verein oder
    Abteilung, Eingang. Das Datum ergibt sich aus den Kündigungsregeln."""

    person = PersonChoice(label="Person", queryset=Person.objects.none())
    department = forms.ModelChoiceField(
        label="Austritt aus",
        queryset=Department.objects.none(),
        required=False,
        empty_label="dem Verein (mit allen Abteilungen)",
    )
    received_on = _date_field("Eingang", "Tag, an dem die Kündigung eingegangen ist; danach richtet sich das Datum.")

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        today = timezone.localdate()
        members = Person.objects.filter(club_membership__isnull=False).filter(
            Q(club_membership__left_on__isnull=True) | Q(club_membership__left_on__gte=today)
        )
        self.fields["person"].queryset = members.order_by("last_name", "first_name", "pk")  # type: ignore[attr-defined]
        self.fields["department"].queryset = Department.objects.order_by("position", "name")  # type: ignore[attr-defined]
        if not self.is_bound:
            self.initial.setdefault("received_on", today)


class LeaveDateForm(forms.Form):
    left_on = _date_field("Austritt zum")
