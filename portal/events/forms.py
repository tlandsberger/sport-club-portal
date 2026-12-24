from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django import forms
from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department
from portal.people.models import FieldDefinition, FieldType, Gender, Person

from . import attachments, closures, organizers, schedules, services, targeting, trainers
from .models import (
    MAX_HOURS_BEFORE,
    Closure,
    Criteria,
    Event,
    EventFunction,
    EventQuestion,
    EventType,
    Occurrence,
    OccurrenceTargetGroup,
    Repeat,
    Schedule,
    TargetGroup,
    TargetGroupTemplate,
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

    layout = (("location", "location_url"), ("host", "host_url"))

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


TRAINER_ROWS = 3  # feste Übungsleiter beim Anlegen; weitere über den Zeitplan bzw. am Termin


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
        # Feste Übungsleiter nur bei genau einem wählbaren Veranstalter: Die Auswahl hängt am Veranstalter, und das
        # Formular filtert beim Umstellen nicht (Ruling R22). Sonst nach dem Anlegen am Zeitplan bzw. Termin.
        self.trainer_rows: list[tuple[str, str]] = []
        self.trainers_later = len(self.organizers_available) > 1
        candidates = [] if self.trainers_later else trainers.eligible_for(self.department)
        functions = EventFunction.objects.filter(department=self.department, is_active=True)
        if candidates and functions.exists():
            persons = Person.objects.filter(pk__in=[person.pk for person in candidates]).order_by(
                "last_name", "first_name", "pk"
            )
            for number in range(1, TRAINER_ROWS + 1):
                person_name, function_name = f"trainer_{number}", f"trainer_function_{number}"
                self.fields[person_name] = forms.ModelChoiceField(
                    label=f"Übungsleiter {number}", queryset=persons, required=False
                )
                self.fields[function_name] = forms.ModelChoiceField(
                    label=f"Funktion {number}", queryset=functions, required=False
                )
                self.trainer_rows.append((person_name, function_name))

    @property
    def trainer_fields(self) -> list[tuple[Any, Any]]:
        return [(self[person], self[function]) for person, function in self.trainer_rows]

    def fixed_trainers(self) -> list[tuple[Person, EventFunction]]:
        """Fest eingeteilte Übungsleiter (Person, Funktion) für ``services.create_event``."""
        result = []
        for person_name, function_name in self.trainer_rows:
            person, function = self.cleaned_data.get(person_name), self.cleaned_data.get(function_name)
            if person and function:
                result.append((person, function))
        return result

    def _clean_trainers(self, mode: Any) -> None:
        seen: set[int] = set()
        for person_name, function_name in self.trainer_rows:
            person, function = self.cleaned_data.get(person_name), self.cleaned_data.get(function_name)
            if person and not function:
                self.add_error(function_name, "Bitte wähle die Funktion.")
            elif function and not person:
                self.add_error(person_name, "Bitte wähle den Übungsleiter.")
            elif person and function:
                if person.pk in seen:
                    self.add_error(person_name, f"{person} ist schon eingeteilt.")
                seen.add(person.pk)
                if mode == "later":
                    self.add_error(person_name, "Übungsleiter lassen sich nur mit Terminen einteilen.")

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
        self._clean_trainers(mode)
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


class ClosurePeriodForm(forms.Form):
    """Zeitraum von Hand anlegen."""

    layout = (("first", "last"),)

    closure_name = forms.CharField(
        label="Eintrag",
        max_length=100,
        help_text="Zum Beispiel „Herbstferien“ oder „Feiertage“.",
        widget=forms.TextInput(attrs={"list": "eintraege"}),
    )
    name = forms.CharField(label="Bezeichnung", max_length=200)
    first = forms.DateField(label="Von", widget=DATE_WIDGET)
    last = forms.DateField(label="Bis", widget=DATE_WIDGET)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("first") and data.get("last") and data["last"] < data["first"]:
            self.add_error("last", "Das Ende liegt vor dem Beginn.")
        return data


class ClosureImportForm(forms.Form):
    """Kalenderdatei hochladen; die gelesenen Zeilen stehen danach in ``rows``."""

    file = forms.FileField(
        label="Kalenderdatei (.ics, höchstens 1 MB)",
        widget=forms.FileInput(attrs={"accept": ".ics,text/calendar"}),
    )
    rows: list[closures.Row]

    def clean_file(self) -> Any:
        upload = self.cleaned_data["file"]
        if upload.size > closures.MAX_BYTES:
            raise forms.ValidationError("Die Datei ist zu groß (höchstens 1 MB).")
        try:
            self.rows = closures.parse(upload.read())
        except closures.ClosureFileError as error:
            raise forms.ValidationError(str(error)) from error
        return upload


class AttachmentForm(forms.Form):
    """Datei an einer Veranstaltung; Endung und Größe prüft ``attachments.add``."""

    file = forms.FileField(
        label="Datei (PDF, JPG, PNG, DOCX, XLSX oder ODT, höchstens 10 MB)",
        widget=forms.FileInput(attrs={"accept": ",".join(sorted(attachments.ALLOWED))}),
    )
    title = forms.CharField(
        label="Bezeichnung", max_length=attachments.TITLE_LENGTH, required=False, help_text="Leer = Dateiname."
    )
    public = forms.BooleanField(
        label="Für Gäste sichtbar", required=False, help_text="Gäste sehen die Datei auch ohne Anmeldung."
    )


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

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        department_id = self.instance.event.department_id
        entries = Closure.objects.filter(Q(department__isnull=True) | Q(department=department_id))
        if not entries.exists():
            return
        field = forms.ModelMultipleChoiceField(
            label="Fällt aus in",
            queryset=entries.select_related("department"),
            required=False,
            widget=forms.CheckboxSelectMultiple,
            initial=list(self.instance.closures.all()) if self.instance.pk else [],
        )
        if department_id is not None:
            field.label_from_instance = lambda obj: f"{obj} ({organizer_name(obj.department)})"  # type: ignore[method-assign]
        self.fields["closures"] = field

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


OUT_OF_RANGE = "Gib ein Datum ab 1900 an."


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
        if day and day < schedules.FIRST_DAY:
            self.add_error("date", OUT_OF_RANGE)
            return data
        if day and day != self.current_day and day > schedules.horizon():
            self.add_error("date", services.TOO_FAR)
            return data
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


class ExportForm(forms.Form):
    layout = (("first", "last"),)

    first = forms.DateField(label="Von", widget=DATE_WIDGET, required=False)
    last = forms.DateField(label="Bis", widget=DATE_WIDGET, required=False)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("first") and data.get("last") and data["last"] < data["first"]:
            self.add_error("last", "Das Ende liegt vor dem Beginn.")
        return data


# Zielgruppen

CRITERIA_FIELDS = ("min_age", "max_age", "genders", "departments")
BOOLEAN_CHOICES = [("", "egal"), ("yes", "Ja"), ("no", "Nein")]


def _json_number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


class CriteriaForm(forms.ModelForm):
    """Kriterien einer Zielgruppe für einen Veranstalter (``department``, leer = Verein). Zur Wahl stehen bei einer
    Abteilung ihre aktiven Felder der Arten Zahl, Auswahl, Mehrfachauswahl und Ja/Nein, beim Verein stattdessen die
    Abteilungen. Felder anderer Veranstalter kennt das Formular nicht; Eingaben dafür bleiben unbeachtet."""

    genders = forms.MultipleChoiceField(
        label="Geschlecht",
        choices=Gender.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Ohne Auswahl alle.",
    )

    def __init__(self, *args: Any, department: Department | None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.department = department
        self.layout: tuple[tuple[str, ...], ...] = (("min_age", "max_age"),)
        departments: forms.ModelMultipleChoiceField = self.fields["departments"]  # type: ignore[assignment]
        if department is None:
            selected = self.instance.departments.values("pk") if self.instance.pk else []
            departments.queryset = Department.objects.filter(Q(is_active=True) | Q(pk__in=selected))
            departments.widget = forms.CheckboxSelectMultiple()
            departments.widget.choices = departments.choices
            departments.help_text = "Nur Mitglieder dieser Abteilungen. Ohne Auswahl alle Vereinsmitglieder."
            self.usable: list[FieldDefinition] = []
        else:
            del self.fields["departments"]
            self.usable = list(
                FieldDefinition.objects.filter(
                    department=department, is_active=True, type__in=targeting.CRITERIA_TYPES
                ).prefetch_related("options")
            )
        stored = self.instance.field_criteria or {}
        for definition in self.usable:
            self._add_field(definition, stored.get(str(definition.pk)) or {})

    def _add_field(self, definition: FieldDefinition, rule: dict[str, Any]) -> None:
        name = f"field_{definition.pk}"
        label = definition.label
        if definition.type == FieldType.NUMBER:
            unit = f" ({definition.unit})" if definition.unit else ""
            for end, text in (("min", "von"), ("max", "bis")):
                self.fields[f"{name}_{end}"] = forms.DecimalField(
                    label=f"{label}{unit} {text}", required=False, localize=True
                )
                self.initial[f"{name}_{end}"] = rule.get(end)
            self.layout += ((f"{name}_min", f"{name}_max"),)
        elif definition.type in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
            self.fields[name] = forms.TypedMultipleChoiceField(
                label=label,
                choices=[(option.pk, option.label) for option in definition.options.all()],
                coerce=int,
                required=False,
                widget=forms.CheckboxSelectMultiple,
                help_text="Mindestens einer der gewählten Werte. Ohne Auswahl alle.",
            )
            self.initial[name] = rule.get("options") or []
        else:
            self.fields[name] = forms.ChoiceField(label=label, choices=BOOLEAN_CHOICES, required=False)
            value = rule.get("value")
            self.initial[name] = "" if value is None else ("yes" if value else "no")

    def _field_criteria(self, data: dict[str, Any]) -> dict[str, Any]:
        criteria: dict[str, Any] = {}
        for definition in self.usable:
            name = f"field_{definition.pk}"
            if definition.type == FieldType.NUMBER:
                low, high = data.get(f"{name}_min"), data.get(f"{name}_max")
                if low is not None and high is not None and high < low:
                    self.add_error(f"{name}_max", "„bis“ liegt unter „von“.")
                if low is not None or high is not None:
                    criteria[str(definition.pk)] = {"min": _json_number(low), "max": _json_number(high)}
            elif definition.type in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
                if data.get(name):
                    criteria[str(definition.pk)] = {"options": list(data[name])}
            elif data.get(name):
                criteria[str(definition.pk)] = {"value": data[name] == "yes"}
        return criteria

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        self.instance.field_criteria = self._field_criteria(data)
        return data

    def selected_departments(self) -> list[Department] | None:
        """Die gewählten Abteilungen (Verein) bzw. ``None`` (Abteilung) für ``services.save_target_group``."""
        if "departments" not in self.fields:
            return None
        return list(self.cleaned_data.get("departments") or [])


class TargetGroupForm(CriteriaForm):
    class Meta:
        model = TargetGroup
        fields = ("name", *CRITERIA_FIELDS)
        help_texts = {"name": "Optional, z. B. für die Anzeige am Termin."}


class OccurrenceTargetGroupForm(CriteriaForm):
    class Meta:
        model = OccurrenceTargetGroup
        fields = ("name", *CRITERIA_FIELDS)


class TargetGroupTemplateForm(CriteriaForm):
    class Meta:
        model = TargetGroupTemplate
        fields = ("name", "description", *CRITERIA_FIELDS)
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class SaveAsTemplateForm(forms.Form):
    name = forms.CharField(label="Name der Vorlage", max_length=100)


def criteria_form(group: Criteria) -> type[CriteriaForm]:
    if isinstance(group, OccurrenceTargetGroup):
        return OccurrenceTargetGroupForm
    if isinstance(group, TargetGroupTemplate):
        return TargetGroupTemplateForm
    return TargetGroupForm


# Angaben bei der Anmeldung


class RegistrationFieldsForm(forms.Form):
    """Abgefragte Abteilungsfelder: Auswahl aus den aktiven Feldern der veranstaltenden Abteilung."""

    selected = forms.ModelMultipleChoiceField(
        label="Abteilungsfelder",
        queryset=FieldDefinition.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Vorbelegt aus dem Abteilungsprofil; selbst änderbare Felder werden dort übernommen.",
    )

    def __init__(self, *args: Any, event: Event, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["selected"]
        field.queryset = FieldDefinition.objects.filter(  # type: ignore[attr-defined]
            department_id=event.department_id or 0, is_active=True
        )
        field.initial = list(event.registration_fields.filter(is_active=True).values_list("pk", flat=True))


class EventQuestionForm(forms.ModelForm):
    """Eigene Frage; Auswahlwerte als Text, ein Wert je Zeile (gespeichert als Liste an ``instance.options``)."""

    options = forms.CharField(
        label="Auswahlwerte",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Nur bei Auswahl und Mehrfachauswahl: ein Wert je Zeile.",
    )

    class Meta:
        model = EventQuestion
        fields = ("label", "type", "required")
        help_texts = {"required": "Muss bei der Anmeldung ausgefüllt werden (nicht bei Ausnahmen)."}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["options"].initial = "\n".join(self.instance.options or [])

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        lines = [line.strip() for line in (cleaned.get("options") or "").splitlines()]
        self.instance.options = list(dict.fromkeys(line for line in lines if line))
        return cleaned


class GuestForm(forms.Form):
    """Daten eines Gastes; beim Eintragen mit der Zustimmung zum Datenschutzhinweis (``consent``)."""

    layout = (
        ("first_name", "last_name"),
        ("birth_date", "gender"),
        ("email", "phone"),
    )

    first_name = forms.CharField(label="Vorname", max_length=100)
    last_name = forms.CharField(label="Nachname", max_length=100)
    birth_date = forms.DateField(label="Geburtsdatum", widget=DATE_WIDGET)
    gender = forms.ChoiceField(label="Geschlecht", required=False, choices=[("", "---------"), *Gender.choices])
    email = forms.EmailField(label="E-Mail", required=False, help_text="Für die Bestätigung und die Gast-Seite.")
    phone = forms.CharField(label="Telefon", max_length=50, required=False)
    home_club = forms.CharField(label="Heimatverein", max_length=200, required=False)
    emergency_contact = forms.CharField(
        label="Notfallkontakt", max_length=200, required=False, help_text="Name und Telefonnummer."
    )
    guardians = forms.CharField(
        label="Erziehungsberechtigte",
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Bei Minderjährigen: Name und Erreichbarkeit.",
    )
    consent = forms.BooleanField(
        label="Der Gast ist mit dem Datenschutzhinweis einverstanden",
        error_messages={"required": "Ohne Einverständnis lässt sich der Gast nicht eintragen."},
    )

    def __init__(self, *args: Any, with_consent: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not with_consent:
            del self.fields["consent"]


class GuestSignupForm(GuestForm):
    """Öffentliche Anmeldung als Gast: Termine, eigene Daten, Zustimmung zum Datenschutzhinweis und ein verstecktes
    Feld ``website`` als Honeypot (Menschen sehen es nicht und lassen es leer)."""

    occurrences = forms.MultipleChoiceField(
        label="Termine",
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Bitte wähle mindestens einen Termin."},
    )
    website = forms.CharField(
        label="Website (bitte leer lassen)",
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )

    def __init__(self, *args: Any, occurrences: list[tuple[int, str]], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["occurrences"].choices = occurrences  # type: ignore[attr-defined]
        email = self.fields["email"]
        email.required = True
        email.help_text = "Hierhin schicken wir den Link zum Bestätigen und zu deiner Gast-Seite."
        self.fields["consent"].label = "Ich habe den Datenschutzhinweis gelesen und bin einverstanden."
        self.fields["consent"].error_messages["required"] = "Ohne dein Einverständnis geht die Anmeldung nicht."

    @property
    def is_spam(self) -> bool:
        return bool((self.data.get("website") or "").strip())


class GuestSelfForm(GuestForm):
    """„Meine Daten ändern“ auf der Gast-Seite; dazu selbst änderbare Felder der Veranstalter (``f<ID>``)."""

    def __init__(self, *args: Any, extra: dict[str, forms.Field], **kwargs: Any) -> None:
        super().__init__(*args, with_consent=False, **kwargs)
        self.fields["email"].required = True
        self.fields["email"].help_text = "Für Mails zu deinen Terminen."
        self.fields.update(extra)
        self.extra_names = list(extra)
