from __future__ import annotations

from datetime import date
from typing import Any

from django import forms
from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department

from . import organizers, schedules, services
from .models import (
    MAX_HOURS_BEFORE,
    Event,
    EventFunction,
    EventType,
    Occurrence,
    Repeat,
    Schedule,
    Weekday,
    WeekOfMonth,
)
from .templatetags.events import organizer_name

DATE_WIDGET = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
TIME_WIDGET = forms.TimeInput(attrs={"type": "time"}, format="%H:%M")
DATETIME_WIDGET = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
END_BEFORE_START = "Das Ende muss nach dem Beginn liegen."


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


class TypeSelect(forms.Select):
    """Merkt an jeder Art ihren Veranstalter, damit ``event-form.js`` die Auswahl passend einschränkt."""

    def create_option(self, name: str, value: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        option = super().create_option(name, value, *args, **kwargs)
        instance = getattr(value, "instance", None)
        if instance is not None:
            option["attrs"]["data-organizer"] = str(instance.department_id or organizers.CLUB_SCOPE)
        return option


class EventForm(forms.ModelForm):
    """Veranstaltung ohne Termine. Der Veranstalter (``department``) steht beim Bearbeiten fest."""

    layout = (("location", "location_url"),)

    class Meta:
        model = Event
        fields = services.EVENT_FIELDS
        widgets = {"description": forms.Textarea(attrs={"rows": 4}), "event_type": TypeSelect}
        help_texts = {"capacity": "Ohne Angabe ist die Zahl der Plätze nicht begrenzt."}

    def __init__(
        self,
        *args: Any,
        department: Department | None,
        organizers_available: list[Department | None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.department = department
        self.organizers_available = organizers_available or [department]
        if self.instance.pk is None:
            self.instance.department = department
        wanted = Q(department__in=[item for item in self.organizers_available if item is not None])
        if None in self.organizers_available:
            wanted |= Q(department__isnull=True)
        current = Q(pk=self.instance.event_type_id)
        types = EventType.objects.filter(wanted & Q(is_active=True) | current).select_related("department")
        if not types.exists():
            del self.fields["event_type"]
            return
        field: forms.ModelChoiceField = self.fields["event_type"]  # type: ignore[assignment]
        field.queryset = types
        if len(self.organizers_available) > 1:
            field.label_from_instance = lambda obj: f"{obj} ({organizer_name(obj.department)})"  # type: ignore[method-assign]


class EventCreateForm(EventForm):
    """Veranstaltung mit ihren Terminen: einmalig, wiederkehrend oder später."""

    DATE_FIELDS = (
        "dates_mode",
        "date",
        "weekdays",
        "start_time",
        "end_time",
        "repeat",
        "interval",
        "week_of_month",
        "valid_from",
        "valid_until",
        "opens_hours_before",
        "closes_hours_before",
    )

    dates_mode = forms.ChoiceField(
        label="Termine",
        choices=[("once", "Einmalig"), ("weekly", "Wiederkehrend"), ("later", "Später anlegen")],
        widget=forms.RadioSelect,
        initial="once",
    )
    date = forms.DateField(label="Datum", required=False, widget=DATE_WIDGET)
    weekdays = forms.TypedMultipleChoiceField(
        label="Wochentage",
        required=False,
        choices=Weekday.choices,
        coerce=int,
        widget=forms.CheckboxSelectMultiple,
    )
    start_time = forms.TimeField(label="Von", required=False, widget=TIME_WIDGET)
    end_time = forms.TimeField(label="Bis", required=False, widget=TIME_WIDGET)
    repeat = forms.ChoiceField(label="Rhythmus", required=False, choices=Repeat.choices, initial=Repeat.WEEKS)
    interval = forms.IntegerField(label="Alle … Wochen", required=False, min_value=1, max_value=52, initial=1)
    week_of_month = forms.TypedChoiceField(
        label="Welche Woche im Monat",
        required=False,
        choices=[("", "---------"), *WeekOfMonth.choices],
        coerce=int,
        empty_value=None,
    )
    valid_from = forms.DateField(label="Gültig ab", required=False, widget=DATE_WIDGET, initial=timezone.localdate)
    valid_until = forms.DateField(label="Gültig bis", required=False, widget=DATE_WIDGET)
    opens_hours_before = forms.IntegerField(
        label="Anmeldung öffnet (Stunden vorher)", required=False, min_value=0, max_value=MAX_HOURS_BEFORE
    )
    closes_hours_before = forms.IntegerField(
        label="Anmeldung schließt (Stunden vorher)", required=False, min_value=0, max_value=MAX_HOURS_BEFORE
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if len(self.organizers_available) > 1:
            self.fields["organizer"] = forms.ChoiceField(
                label="Veranstalter",
                choices=[(organizers.scope_of(item), organizer_name(item)) for item in self.organizers_available],
                initial=organizers.scope_of(self.department),
            )
            self.order_fields(["organizer", "title"])

    def _require(self, *names: str) -> None:
        for name in names:
            if self.cleaned_data.get(name) in (None, "", []) and name not in self.errors:
                self.add_error(name, "Dieses Feld ist zwingend erforderlich.")

    def _check_hours(self, data: dict[str, Any]) -> None:
        opens, closes = data.get("opens_hours_before"), data.get("closes_hours_before")
        if opens is not None and closes is not None and closes >= opens:
            self.add_error("closes_hours_before", "Die Anmeldung muss nach dem Öffnen schließen.")

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        mode = data.get("dates_mode")
        if mode in ("once", "weekly"):
            start, end = data.get("start_time"), data.get("end_time")
            self._require("start_time", "end_time")
            if start and end and end <= start:
                self.add_error("end_time", END_BEFORE_START)
            self._check_hours(data)
        if mode == "once":
            self._require("date")
            if data.get("date") and data["date"] > schedules.horizon():
                self.add_error("date", services.TOO_FAR)
        elif mode == "weekly":
            self._require("weekdays", "valid_from")
            first, last = data.get("valid_from"), data.get("valid_until")
            if first and last and last < first:
                self.add_error("valid_until", "„Gültig bis“ liegt vor „Gültig ab“.")
            if data.get("repeat") == Repeat.MONTH:
                self._require("week_of_month")
        return data

    def event_data(self) -> dict[str, Any]:
        data = {name: self.cleaned_data[name] for name in services.EVENT_FIELDS if name in self.fields}
        return {"department": self.department, **data}

    def dates(self) -> tuple[Any, dict[str, Any] | None, dict[str, Any] | None]:
        """``dates_mode``, ``once`` und ``weekly`` für ``services.create_event``."""
        data = self.cleaned_data
        common = {name: data[name] for name in ("start_time", "end_time", "opens_hours_before", "closes_hours_before")}
        mode = data["dates_mode"]
        if mode == "once":
            return mode, {"date": data["date"], **common}, None
        if mode == "weekly":
            monthly = data["repeat"] == Repeat.MONTH
            weekly = {
                **common,
                "weekdays": data["weekdays"],
                "repeat": data["repeat"] or Repeat.WEEKS,
                "interval": 1 if monthly else data["interval"] or 1,
                "week_of_month": data["week_of_month"] if monthly else None,
                "valid_from": data["valid_from"],
                "valid_until": data["valid_until"],
            }
            return mode, None, weekly
        return mode, None, None


class ScheduleForm(forms.ModelForm):
    layout = (
        ("start_time", "end_time"),
        ("valid_from", "valid_until"),
        ("opens_hours_before", "closes_hours_before"),
    )

    class Meta:
        model = Schedule
        fields = services.SCHEDULE_FIELDS
        widgets = {
            "start_time": TIME_WIDGET,
            "end_time": TIME_WIDGET,
            "valid_from": DATE_WIDGET,
            "valid_until": DATE_WIDGET,
        }

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("repeat") == Repeat.MONTH:
            data["interval"] = 1
        else:
            data["week_of_month"] = None
        opens, closes = data.get("opens_hours_before"), data.get("closes_hours_before")
        if opens is not None and closes is not None and closes >= opens:
            self.add_error("closes_hours_before", "Die Anmeldung muss nach dem Öffnen schließen.")
        return data


class OccurrenceForm(forms.Form):
    """Einzelner Termin; Datum und Uhrzeit sind Ortszeit."""

    layout = (("start_time", "end_time"), ("registration_opens_at", "registration_closes_at"))

    date = forms.DateField(label="Datum", widget=DATE_WIDGET)
    start_time = forms.TimeField(label="Von", widget=TIME_WIDGET)
    end_time = forms.TimeField(label="Bis", widget=TIME_WIDGET)
    location = forms.CharField(
        label="Ort", max_length=200, required=False, help_text="Ohne Angabe gilt der Ort der Veranstaltung."
    )
    note = forms.CharField(label="Hinweis", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    registration_opens_at = forms.DateTimeField(label="Anmeldung öffnet", required=False, widget=DATETIME_WIDGET)
    registration_closes_at = forms.DateTimeField(label="Anmeldung schließt", required=False, widget=DATETIME_WIDGET)

    def __init__(self, *args: Any, occurrence: Occurrence | None = None, **kwargs: Any) -> None:
        self.occurrence = occurrence
        self.current_day: date | None = None
        if occurrence is not None:
            start, end = timezone.localtime(occurrence.starts_at), timezone.localtime(occurrence.ends_at)
            self.current_day = start.date()
            names = ("location", "note", "registration_opens_at", "registration_closes_at")
            kwargs["initial"] = {
                "date": start.date(),
                "start_time": start.time(),
                "end_time": end.time(),
                **{name: getattr(occurrence, name) for name in names},
            }
        super().__init__(*args, **kwargs)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        day, start, end = data.get("date"), data.get("start_time"), data.get("end_time")
        if start and end and end <= start:
            self.add_error("end_time", END_BEFORE_START)
        if day and day != self.current_day and day > schedules.horizon():
            self.add_error("date", services.TOO_FAR)
        window = data
        if self.occurrence and day and start:
            # Prüfen, was gespeichert wird: Ein verschobener Beginn nimmt das Anmeldefenster mit.
            moved = {**data, "starts_at": schedules.local_datetime(day, start)}
            window = services.shift_registration(self.occurrence, moved)
        opens, closes = window.get("registration_opens_at"), window.get("registration_closes_at")
        if opens and closes and closes <= opens:
            self.add_error("registration_closes_at", "Die Anmeldung muss nach dem Öffnen schließen.")
        return data

    def values(self) -> dict[str, Any]:
        """Die Felder des Termins für ``services``."""
        data = self.cleaned_data
        names = ("location", "note", "registration_opens_at", "registration_closes_at")
        return {
            "starts_at": schedules.local_datetime(data["date"], data["start_time"]),
            "ends_at": schedules.local_datetime(data["date"], data["end_time"]),
            **{name: data[name] for name in names},
        }


class CancelForm(forms.Form):
    reason = forms.CharField(label="Grund", max_length=200, required=False)


class CancelRangeForm(forms.Form):
    layout = (("first", "last"),)

    first = forms.DateField(label="Von", widget=DATE_WIDGET)
    last = forms.DateField(label="Bis", widget=DATE_WIDGET)
    reason = forms.CharField(label="Grund", max_length=200, required=False)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("first") and data.get("last") and data["last"] < data["first"]:
            self.add_error("last", "Das Ende liegt vor dem Beginn.")
        return data
