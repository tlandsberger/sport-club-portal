from __future__ import annotations

from typing import Any

from django import forms
from django.db.models import Q

from .models import EventFunction, EventType


class EventTypeForm(forms.ModelForm):
    class Meta:
        model = EventType
        fields = ("name", "is_active")


class EventFunctionForm(forms.ModelForm):
    """Zur Auswahl stehen die aktiven Arten des Veranstalters (``instance.department``) und bereits gewählte."""

    class Meta:
        model = EventFunction
        fields = ("name", "event_types", "is_billable", "is_active")
        widgets = {"event_types": forms.CheckboxSelectMultiple}
        help_texts = {
            "event_types": "Ohne Auswahl gilt die Funktion für alle Arten.",
            "is_billable": "Die Stunden in dieser Funktion zählen für die Abrechnung.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        selected = self.instance.event_types.values("pk") if self.instance.pk else []
        types = EventType.objects.filter(department=self.instance.department_id).filter(
            Q(is_active=True) | Q(pk__in=selected)
        )
        if types.exists():
            self.fields["event_types"].queryset = types  # type: ignore[attr-defined]
        else:
            del self.fields["event_types"]
