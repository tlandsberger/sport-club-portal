from __future__ import annotations

from decimal import Decimal
from typing import Any

from django import forms
from django.utils import timezone

from portal.events.models import EventFunction
from portal.people.models import Person

DATE_WIDGET = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class PersonChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj: Any) -> str:
        return str(obj.display_name)


class RateForm(forms.Form):
    """„Satz hinzufügen“: Personen und Funktionen gibt die Seite vor (nur, was der Benutzer pflegen darf)."""

    person = PersonChoiceField(label="Übungsleiter", queryset=Person.objects.none())
    function = forms.ModelChoiceField(label="Funktion", queryset=EventFunction.objects.none())
    valid_from = forms.DateField(label="Gültig ab", widget=DATE_WIDGET)
    amount = forms.DecimalField(
        label="Betrag je Stunde (€)",
        max_digits=7,
        decimal_places=2,
        min_value=Decimal("0.01"),
        localize=True,
        help_text="Zum Beispiel 15,00.",
    )

    def __init__(self, *args: Any, persons: list[Person], functions: list[EventFunction], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        ordered = ("last_name", "first_name", "pk")
        self.fields["person"].queryset = Person.objects.filter(  # type: ignore[attr-defined]
            pk__in=[person.pk for person in persons]
        ).order_by(*ordered)
        self.fields["function"].queryset = EventFunction.objects.filter(  # type: ignore[attr-defined]
            pk__in=[function.pk for function in functions]
        )
        if not self.is_bound:
            self.fields["valid_from"].initial = timezone.localdate()


class ReturnForm(forms.Form):
    """„Zurückgeben“: Rückmeldung ist Pflicht, die Person sieht sie unter „Meine Abrechnung“."""

    feedback = forms.CharField(
        label="Rückmeldung",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Was ist zu ändern? Die Rückmeldung steht unter „Meine Abrechnung“.",
        error_messages={"required": "Gib eine Rückmeldung an, damit klar ist, was zu ändern ist."},
    )
