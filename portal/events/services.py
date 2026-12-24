"""Fachlogik der Veranstaltungen: Kataloge (Arten und Funktionen), Veranstaltungen, Zeitpläne und Termine.

Rechte prüfen die Views (``rights.py``). ``by`` ist der handelnde Benutzer.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from typing import Any, Literal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, ProtectedError, Q, QuerySet
from django.forms import ModelForm
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.people.models import FieldDefinition

from . import closures as closure_service
from . import hooks, registration, schedules, targeting, trainers
from .models import (
    INACTIVE_STATUSES,
    CalendarFeed,
    CatalogEntry,
    Closure,
    ClosurePeriod,
    Criteria,
    Event,
    EventFavorite,
    EventFunction,
    EventQuestion,
    EventType,
    GuestProfile,
    Occurrence,
    OccurrenceTargetGroup,
    Participation,
    Schedule,
    TargetGroup,
    TargetGroupTemplate,
)


class InUseError(Exception):
    """Der Eintrag wird verwendet und lässt sich nur deaktivieren."""


def type_usage(event_type: EventType) -> int:
    """Zahl der Veranstaltungen mit dieser Art."""
    return event_type.events.count()


def type_usage_map(types: QuerySet[EventType]) -> dict[int, int]:
    """``type_usage`` für viele Arten in einer Abfrage."""
    return dict(types.annotate(used=Count("events")).values_list("pk", "used"))


# Weitere Verwendungen von Funktionen, die andere Apps anmelden (Etappe 3: Stundensätze); ``events`` kennt sie nicht.
# Bekommt Funktions-IDs, liefert die Zahl der Verwendungen je ID (fehlende = 0).
FunctionUsage = Callable[[list[int]], dict[int, int]]
_function_usages: list[FunctionUsage] = []


def register_function_usage(func: FunctionUsage) -> None:
    """Weitere Verwendungen von Funktionen anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal.
    Verwendete Funktionen lassen sich nur deaktivieren."""
    if func not in _function_usages:
        _function_usages.append(func)


def _registered_usage(ids: list[int]) -> dict[int, int]:
    total: dict[int, int] = {}
    for func in list(_function_usages):
        for pk, count in func(ids).items():
            total[pk] = total.get(pk, 0) + count
    return total


def function_usage(function: EventFunction) -> int:
    """Zahl der Verwendungen einer Funktion: Teilnahmen mit dieser Funktion (jeder Status), fest eingeteilte
    Übungsleiter von Zeitplänen und die angemeldeten Verwendungen (``register_function_usage``)."""
    registered = _registered_usage([function.pk]).get(function.pk, 0)
    return function.participations.count() + function.schedule_trainers.count() + registered


def function_usage_map(functions: QuerySet[EventFunction]) -> dict[int, int]:
    """``function_usage`` für viele Funktionen, ohne Abfrage je Funktion."""
    used = list(
        functions.annotate(
            in_participations=Count("participations", distinct=True),
            in_schedules=Count("schedule_trainers", distinct=True),
        ).values_list("pk", "in_participations", "in_schedules")
    )
    registered = _registered_usage([pk for pk, _, _ in used]) if _function_usages else {}
    return {pk: participations + fixed + registered.get(pk, 0) for pk, participations, fixed in used}


def usage_map(model: type[CatalogEntry], entries: QuerySet[Any]) -> dict[int, int]:
    """Verwendungen je Eintrag für die Katalogliste, ohne Abfrage je Zeile."""
    if model is EventType:
        return type_usage_map(entries)
    return function_usage_map(entries)


def usage(entry: CatalogEntry) -> int:
    return function_usage(entry) if isinstance(entry, EventFunction) else type_usage(entry)  # type: ignore[arg-type]


def _key(entry: CatalogEntry) -> str:
    return "event_function" if isinstance(entry, EventFunction) else "event_type"


def _describe(entry: CatalogEntry) -> str:
    organizer = f"Abteilung {entry.department}" if entry.department else "Verein"
    return f"{entry._meta.verbose_name} „{entry}“ ({organizer})"


def snapshot(entry: CatalogEntry) -> dict[str, Any]:
    names = ["name", "is_active"]
    if isinstance(entry, EventFunction):
        names += ["event_types", "is_billable"]
    return audit.snapshot(entry, names)


@transaction.atomic
def save_entry(form: ModelForm, before: dict[str, Any], *, actor: Any) -> CatalogEntry:
    """Gültiges Formular speichern und protokollieren. ``before`` ist der ``snapshot`` vor der Prüfung des Formulars
    (die ändert die Instanz); beim Anlegen leer."""
    entry: CatalogEntry = form.save()
    after = snapshot(entry)
    changes = audit.diff(before, after, audit.labels_for(type(entry), after))
    if before and not changes:
        return entry
    if not before:
        action, verb = "create", "angelegt"
    elif before["is_active"] and not entry.is_active:
        action, verb = "deactivate", "deaktiviert"
    elif entry.is_active and not before["is_active"]:
        action, verb = "activate", "aktiviert"
    else:
        action, verb = "update", "geändert"
    audit.log(Area.EVENTS, f"{_key(entry)}_{action}", f"{_describe(entry)} {verb}", actor=actor, changes=changes)
    return entry


@transaction.atomic
def delete_entry(entry: CatalogEntry, *, actor: Any) -> None:
    """Nur unbenutzte Einträge löschen, sonst ``InUseError``."""
    in_use = InUseError(f"„{entry}“ wird verwendet. Du kannst den Eintrag nur deaktivieren.")
    if usage(entry):
        raise in_use
    action, text = f"{_key(entry)}_delete", f"{_describe(entry)} gelöscht"
    try:
        with transaction.atomic():
            entry.delete()
    except ProtectedError:  # Sicherheitsnetz für Verweise, die keine Verwendung angemeldet haben
        raise in_use from None
    audit.log(Area.EVENTS, action, text, actor=actor)


# Veranstaltungen, Zeitpläne, Termine

EVENT_FIELDS = (
    "title",
    "event_type",
    "location",
    "location_url",
    "host",
    "host_url",
    "description",
    "capacity",
    "trainers_count",
    "target_mode",
    "guests_welcome",
)
SCHEDULE_FIELDS = (
    "weekday",
    "repeat",
    "interval",
    "week_of_month",
    "start_time",
    "end_time",
    "valid_from",
    "valid_until",
    "opens_hours_before",
    "closes_hours_before",
)
OCCURRENCE_FIELDS = (
    "starts_at",
    "ends_at",
    "location",
    "note",
    "registration_opens_at",
    "registration_closes_at",
    "trainers_count",
)
# Änderungen an diesen Feldern betreffen die Teilnehmenden (Haken ``changed``).
NOTIFY_FIELDS = ("starts_at", "ends_at", "location")
BLOCKERS_SHOWN = 5
TOO_FAR = "Termine lassen sich höchstens 12 Monate im Voraus anlegen."


def _check_horizon(starts_at: datetime) -> None:
    if timezone.localtime(starts_at).date() > schedules.horizon():
        raise ValidationError(TOO_FAR)


def _organizer_text(department: Department | None) -> str:
    return f"Abteilung {department}" if department else "Verein"


def _event_text(event: Event) -> str:
    return f"Veranstaltung „{event}“ ({_organizer_text(event.department)})"


def event_snapshot(event: Event) -> dict[str, Any]:
    return audit.snapshot(event, EVENT_FIELDS)


def schedule_snapshot(schedule: Schedule) -> dict[str, Any]:
    values = audit.snapshot(schedule, SCHEDULE_FIELDS)
    values["weekday"] = schedule.get_weekday_display()  # Montag ist 0 und gälte sonst als leer
    for name in ("start_time", "end_time"):
        values[name] = f"{values[name]:%H:%M}" if values[name] else ""
    return values


def _log(
    action: str, text: str, by: Any, before: dict[str, Any], after: dict[str, Any], model: type[Any]
) -> dict[str, Any]:
    changes = audit.diff(before, after, audit.labels_for(model, after))
    audit.log(Area.EVENTS, action, text, actor=by, changes=changes)
    return changes


@transaction.atomic
def create_event(
    data: dict[str, Any],
    *,
    dates_mode: Literal["once", "weekly", "later"],
    once: dict[str, Any] | None,
    weekly: dict[str, Any] | None,
    by: Any,
    fixed_trainers: list[tuple[Any, EventFunction]] | None = None,
) -> Event:
    """Veranstaltung mit ihren Terminen anlegen: einmalig (``once``: ``date``, ``start_time``, ``end_time``),
    wiederkehrend (``weekly``: ``weekdays`` und die übrigen Felder des Zeitplans, je Wochentag einer) oder später.
    ``fixed_trainers`` (Person, Funktion): bei „wiederkehrend“ fest eingeteilte Übungsleiter jedes Zeitplans, bei
    „einmalig“ die Funktion am Termin; nur, wer die Funktion übernehmen darf (Ruling R19).
    Alles oder nichts: ``ValidationError`` speichert nichts."""
    event = Event(**data)
    event.full_clean()
    event.save()
    _log("event_create", f"{_event_text(event)} angelegt", by, {}, event_snapshot(event), Event)
    if dates_mode == "once" and once:
        starts_at = schedules.local_datetime(once["date"], once["start_time"])
        add_occurrence(
            event,
            {
                "starts_at": starts_at,
                "ends_at": schedules.local_datetime(once["date"], once["end_time"]),
                "registration_opens_at": schedules.hours_before(starts_at, once.get("opens_hours_before")),
                "registration_closes_at": schedules.hours_before(starts_at, once.get("closes_hours_before")),
            },
            by,
        )
    elif dates_mode == "weekly" and weekly:
        values = {key: value for key, value in weekly.items() if key != "weekdays"}
        for weekday in weekly["weekdays"]:
            save_schedule(Schedule(event=event, weekday=weekday, **values), {}, by=by)
    _add_fixed_trainers(event, fixed_trainers or [], by)
    return event


def _add_fixed_trainers(event: Event, fixed: list[tuple[Any, EventFunction]], by: Any) -> None:
    if not fixed:
        return
    for person, function in fixed:  # erst alles prüfen, dann einteilen
        reason = trainers.function_unavailable(person, function, event)
        if reason:
            raise ValidationError(reason)
    occurrences = list(event.occurrences.filter(schedule__isnull=True))
    try:
        for person, function in fixed:
            for schedule in event.schedules.all():
                schedule.event = event
                trainers.save_schedule_trainer(schedule, person, function, by)
            for occurrence in occurrences:
                trainers.set_function(occurrence, person, function, by)
    except trainers.TrainerError as problem:
        raise ValidationError(str(problem)) from problem


def update_event(event: Event, before: dict[str, Any], *, by: Any) -> None:
    """Geänderte Veranstaltung speichern; ``before`` ist der ``event_snapshot`` vor der Änderung."""
    with transaction.atomic():
        event.full_clean()
        event.save()
        after = event_snapshot(event)
        if audit.diff(before, after):
            _log("event_update", f"{_event_text(event)} geändert", by, before, after, Event)
    if any(before.get(name) != after.get(name) for name in ("capacity", "trainers_count")):
        registration.promote_upcoming(event, by=by)
    if before.get("location") != after.get("location"):
        upcoming = event.occurrences.filter(location="", cancelled_at__isnull=True, ends_at__gt=timezone.now())
        affected = list(upcoming.order_by("starts_at", "pk"))
        if affected:
            hooks.emit("location_changed", event=event, occurrences=affected, by=by)


HAS_REGISTRATIONS = "Veranstaltung hat Anmeldungen – sage die Termine ab."

# Weitere Verweise auf Teilnahmen, die andere Apps anmelden (Etappe 3: Zeilen einer Abrechnung); ``events`` kennt sie
# nicht. Bekommt die Teilnahmen (QuerySet) und liefert, ob eine davon verwendet wird; dann bleibt die Veranstaltung.
ParticipationReference = Callable[[QuerySet[Participation]], bool]
_participation_references: list[ParticipationReference] = []


def register_participation_reference(func: ParticipationReference) -> None:
    """Verweis anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if func not in _participation_references:
        _participation_references.append(func)


def participations_referenced(rows: QuerySet[Participation]) -> bool:
    return any(func(rows) for func in list(_participation_references))


def has_registrations(event: Event) -> bool:
    """Gibt es Anmeldungen (nicht abgemeldet), bestätigte Stunden oder angemeldete Verweise
    (``register_participation_reference``) an Terminen der Veranstaltung? Eingeteilte
    Übungsleiter ohne bestätigte Stunden zählen nicht (Ruling R16), sonst ließen sich Veranstaltungen mit festen
    Übungsleitern nicht löschen."""
    registered = Q(function__isnull=True) & ~Q(status__in=INACTIVE_STATUSES)
    rows = Participation.objects.filter(occurrence__event=event)
    return rows.filter(registered | Q(confirmed_at__isnull=False)).exists() or participations_referenced(rows)


@transaction.atomic
def delete_event(event: Event, by: Any) -> None:
    """Veranstaltung mit Zeitplänen und Terminen löschen; nicht, solange es Anmeldungen (nicht abgemeldet) oder
    bestätigte Stunden gibt (``has_registrations``, Ruling R16; dann ``ValidationError``: Termine absagen statt
    löschen). Eingeteilte Übungsleiter ohne bestätigte Stunden werden mit gelöscht."""
    if has_registrations(event):
        raise ValidationError(HAS_REGISTRATIONS)
    text = f"{_event_text(event)} gelöscht"
    try:
        with transaction.atomic():
            event.delete()
    except ProtectedError:  # Sicherheitsnetz für Verweise, die nicht angemeldet sind
        raise ValidationError(HAS_REGISTRATIONS) from None
    audit.log(Area.EVENTS, "event_delete", text, actor=by)


@transaction.atomic
def save_schedule(
    schedule: Schedule, before: dict[str, Any], *, by: Any, closures: list[Closure] | None = None
) -> list[Occurrence]:
    """Zeitplan anlegen (``before`` leer) oder ändern und die Termine erzeugen. ``closures``: „Fällt aus in“
    (``None`` lässt die Auswahl). Liefert die zukünftigen Termine, die eine Änderung nicht ersetzen konnte."""
    schedule.full_clean()
    is_new = schedule.pk is None
    schedule.save()
    # Vor dem Erzeugen: Neue Termine entstehen gleich abgesagt, wenn sie in die Ferien fallen.
    closures_changed = closures is not None and closure_service.assign(schedule, closures, by)
    after = schedule_snapshot(schedule)
    if is_new:
        _log("schedule_create", f"Zeitplan für {_event_text(schedule.event)} angelegt", by, {}, after, Schedule)
        schedules.generate(schedule)
        return []
    kept: list[Occurrence] = []
    if audit.diff(before, after):
        _log("schedule_update", f"Zeitplan für {_event_text(schedule.event)} geändert", by, before, after, Schedule)
        kept = schedules.regenerate(schedule)
    if closures_changed:
        closure_service.sync([schedule], by=by)
    return kept


@transaction.atomic
def delete_schedule(schedule: Schedule, by: Any) -> list[Occurrence]:
    """Zeitplan löschen. Vergangene und berührte Termine bleiben; liefert die zukünftigen davon."""
    kept = schedules.remove_untouched(schedule)
    text = f"Zeitplan „{schedule}“ für {_event_text(schedule.event)} gelöscht"
    schedule.delete()
    audit.log(Area.EVENTS, "schedule_delete", text, actor=by)
    return kept


@transaction.atomic
def add_occurrence(event: Event, fields: dict[str, Any], by: Any) -> Occurrence:
    """Einzelnen Termin ohne Zeitplan anlegen."""
    occurrence = Occurrence(event=event, **fields)
    occurrence.full_clean()
    _check_horizon(occurrence.starts_at)
    occurrence.save()
    after = audit.snapshot(occurrence, OCCURRENCE_FIELDS)
    _log("occurrence_create", f"Termin „{occurrence}“ angelegt", by, {}, after, Occurrence)
    return occurrence


def shift_registration(occurrence: Occurrence, fields: dict[str, Any]) -> dict[str, Any]:
    """Verschiebt sich der Beginn, rücken die nicht ausdrücklich geänderten Zeitpunkte der Anmeldung um denselben
    Betrag mit."""
    starts_at = fields.get("starts_at")
    if not starts_at or starts_at == occurrence.starts_at:
        return fields
    delta = starts_at.astimezone(UTC) - occurrence.starts_at.astimezone(UTC)
    shifted = dict(fields)
    for name in ("registration_opens_at", "registration_closes_at"):
        stored = getattr(occurrence, name)
        if stored and shifted.get(name, stored) == stored:
            shifted[name] = timezone.localtime(stored.astimezone(UTC) + delta)
    return shifted


def _not_over(occurrence: Occurrence) -> bool:
    """Noch nicht beendet: Nur dann erfahren andere Module von Änderungen."""
    return occurrence.ends_at > timezone.now()


def update_occurrence(occurrence: Occurrence, fields: dict[str, Any], by: Any) -> None:
    """Einen Termin ändern; er gilt danach als abweichend. Ändern sich Zeit oder Ort, folgt der Haken ``changed``."""
    fields = shift_registration(occurrence, fields)
    with transaction.atomic():
        before = audit.snapshot(occurrence, OCCURRENCE_FIELDS)
        changed = [name for name, value in fields.items() if getattr(occurrence, name) != value]
        if not changed:
            return
        for name in changed:
            setattr(occurrence, name, fields[name])
        if {"starts_at", "ends_at"} & set(changed):
            locked = trainers.occurrence_locked(occurrence)
            if locked:
                raise ValidationError(f"Die Zeit lässt sich nicht mehr ändern: {locked}")
        occurrence.full_clean()
        if "starts_at" in changed:
            _check_horizon(occurrence.starts_at)
        occurrence.is_modified = True
        occurrence.save()
        after = audit.snapshot(occurrence, OCCURRENCE_FIELDS)
        _log("occurrence_update", f"Termin „{occurrence}“ geändert", by, before, after, Occurrence)
    relevant = [name for name in NOTIFY_FIELDS if name in changed]
    if relevant and _not_over(occurrence) and not occurrence.is_cancelled:
        hooks.emit("changed", occurrence=occurrence, by=by, fields=relevant)
    if "trainers_count" in changed:
        registration.promote(occurrence, by=by)


def _cancel(occurrence: Occurrence, by: Any, reason: str, closure_period: ClosurePeriod | None = None) -> bool:
    """Liefert, ob der Termin neu abgesagt ist. Eine Absage von Hand übernimmt eine Absage durch Ferien: Sie bleibt
    dann auch ohne den Zeitraum bestehen."""
    taken_over = closure_period is None and occurrence.closure_period_id is not None
    if occurrence.is_cancelled and not taken_over:
        return False
    newly = not occurrence.is_cancelled
    occurrence.cancelled_at = occurrence.cancelled_at or timezone.now()
    occurrence.cancel_reason = reason
    occurrence.closure_period = closure_period
    occurrence.save(update_fields=["cancelled_at", "cancel_reason", "closure_period"])
    changes = {"Grund": ["", reason]} if reason else {}
    audit.log(Area.EVENTS, "occurrence_cancel", f"Termin „{occurrence}“ abgesagt", actor=by, changes=changes)
    return newly


def cancel(
    occurrence: Occurrence,
    by: Any,
    *,
    reason: str = "",
    notify: bool = True,
    closure_period: ClosurePeriod | None = None,
) -> None:
    with transaction.atomic():
        done = _cancel(occurrence, by, reason, closure_period)
    if done and notify:
        hooks.emit("cancelled", occurrence=occurrence, by=by)


def cancel_range(event: Event, first: date, last: date, by: Any, *, reason: str = "") -> int:
    """Alle noch nicht beendeten Termine vom ``first`` bis ``last`` absagen; liefert ihre Zahl (einschließlich der
    wegen Ferien ausgefallenen, die damit von Hand abgesagt sind)."""
    with transaction.atomic():
        found = event.occurrences.filter(
            Q(cancelled_at__isnull=True) | Q(closure_period__isnull=False),
            ends_at__gt=timezone.now(),
            starts_at__gte=schedules.local_datetime(first, time.min),
            starts_at__lte=schedules.local_datetime(last, time.max),
        ).select_related("event")
        affected = list(found)
        cancelled = [occurrence for occurrence in affected if _cancel(occurrence, by, reason)]
    for occurrence in cancelled:
        hooks.emit("cancelled", occurrence=occurrence, by=by)
    return len(affected)


def uncancel(occurrence: Occurrence, by: Any, *, notify: bool = True, exempt: bool = False) -> None:
    """Die Absage zurücknehmen: Der Termin findet statt. ``exempt``: trotz Ferien, der Abgleich sagt ihn nicht
    wieder ab."""
    with transaction.atomic():
        if not occurrence.is_cancelled:
            return
        occurrence.cancelled_at = None
        occurrence.cancel_reason = ""
        occurrence.closure_period = None
        occurrence.closure_exempt = occurrence.closure_exempt or exempt
        occurrence.save(update_fields=["cancelled_at", "cancel_reason", "closure_period", "closure_exempt"])
        audit.log(Area.EVENTS, "occurrence_uncancel", f"Termin „{occurrence}“ findet statt", actor=by)
    if notify and _not_over(occurrence):
        hooks.emit("uncancelled", occurrence=occurrence, by=by)


def upcoming_blockers(department: Department) -> list[str]:
    """Für ``club.services.register_deactivation_check``: kommende, nicht abgesagte Termine der Abteilung."""
    upcoming = (
        Occurrence.objects.filter(event__department=department, cancelled_at__isnull=True, ends_at__gt=timezone.now())
        .select_related("event")
        .order_by("starts_at")
    )
    count = upcoming.count()
    if not count:
        return []
    names = [str(occurrence) for occurrence in upcoming[:BLOCKERS_SHOWN]]
    if count > BLOCKERS_SHOWN:
        names.append(f"{count - BLOCKERS_SHOWN} weitere")
    noun = "kommender Termin" if count == 1 else "kommende Termine"
    return [f"{count} {noun}: {', '.join(names)}"]


# Zielgruppen

CRITERIA_LABELS = {
    "name": "Bezeichnung",
    "description": "Beschreibung",
    "min_age": "Alter von",
    "max_age": "Alter bis",
    "genders": "Geschlecht",
    "departments": "Abteilungen",
}


def criteria_department(group: Criteria) -> Department | None:
    """Veranstalter, zu dem die Zielgruppe gehört."""
    if isinstance(group, TargetGroup):
        return group.event.department
    if isinstance(group, OccurrenceTargetGroup):
        return group.occurrence.event.department
    return group.department  # type: ignore[attr-defined]


def _group_text(group: Criteria) -> str:
    name = f"„{group.name}“" if group.name else "ohne Bezeichnung"  # type: ignore[attr-defined]
    if isinstance(group, TargetGroup):
        return f"Zielgruppe {name} von {_event_text(group.event)}"
    if isinstance(group, OccurrenceTargetGroup):
        return f"Zielgruppe {name} von Termin „{group.occurrence}“"
    return f"Zielgruppen-Vorlage {name} ({_organizer_text(criteria_department(group))})"


def _group_action(group: Criteria) -> str:
    if isinstance(group, TargetGroup):
        return "target_group"
    if isinstance(group, OccurrenceTargetGroup):
        return "occurrence_target_group"
    return "target_group_template"


def criteria_snapshot(group: Criteria) -> dict[str, Any]:
    """Lesbare Werte der Zielgruppe für das Protokoll; Abteilungsfelder mit ihrer Bezeichnung."""
    values: dict[str, Any] = {"name": group.name}  # type: ignore[attr-defined]
    if isinstance(group, TargetGroupTemplate):
        values["description"] = group.description
    values["min_age"], values["max_age"] = group.min_age, group.max_age
    values["genders"] = targeting.gender_text(group.genders)
    values["departments"] = sorted(str(item) for item in group.departments.all()) if group.pk else []
    for key, _label, text in targeting.field_texts(group.field_criteria):
        values[f"field:{key}"] = text
    return values


def _labels(*snapshots: dict[str, Any]) -> dict[str, str]:
    labels = dict(CRITERIA_LABELS)
    for item in snapshots:
        for key in item:
            if key.startswith("field:"):
                labels[key] = targeting.field_label(key.removeprefix("field:"))
    return labels


def _log_group(group: Criteria, verb: str, by: Any, before: dict[str, Any], after: dict[str, Any]) -> None:
    labels = _labels(before, after)
    changes = audit.diff(before, after, labels)
    for key in before.keys() - after.keys():  # Kriterium für ein Feld entfernt
        changes[labels.get(key, key)] = [before[key], None]
    verbs = {"create": "angelegt", "update": "geändert"}
    audit.log(
        Area.EVENTS, f"{_group_action(group)}_{verb}", f"{_group_text(group)} {verbs[verb]}", actor=by, changes=changes
    )


def check_field_criteria(department: Department | None, criteria: dict[str, Any]) -> None:
    """Nur aktive, als Kriterium nutzbare Felder des Veranstalters mit passender Form; sonst ``ValidationError``.
    Vereinsveranstaltungen kennen keine Felder."""
    if not criteria:
        return
    if department is None:
        raise ValidationError("Vereinsveranstaltungen kennen keine Abteilungsfelder als Kriterium.")
    keys = [int(key) for key in criteria if str(key).isdigit()]
    usable = {
        field.pk: field
        for field in department.fields.filter(
            pk__in=keys, is_active=True, type__in=targeting.CRITERIA_TYPES
        ).prefetch_related("options")
    }
    for key, rule in criteria.items():
        field = usable.get(int(key)) if str(key).isdigit() else None
        if field is None or not targeting.valid_rule(field, rule, {option.pk for option in field.options.all()}):
            raise ValidationError("Dieses Feld lässt sich hier nicht als Kriterium verwenden.")


@transaction.atomic
def save_target_group(
    group: Criteria,
    *,
    departments: list[Department] | None = None,
    before: dict[str, Any] | None = None,
    by: Any,
) -> Criteria:
    """Zielgruppe, Termin-Zielgruppe oder Vorlage anlegen (``before`` leer) bzw. ändern und protokollieren.
    ``departments`` nur bei Vereinsveranstaltungen; ``None`` lässt sie unverändert."""
    organizer = criteria_department(group)
    if isinstance(group, OccurrenceTargetGroup) and not group.occurrence.custom_target_groups:
        raise ValidationError("Der Termin übernimmt die Zielgruppen der Veranstaltung.")
    check_field_criteria(organizer, group.field_criteria)
    if organizer is not None:
        departments = []
    group.full_clean()
    group.save()
    if departments is not None:
        group.departments.set(departments)
    after = criteria_snapshot(group)
    if before is None:
        _log_group(group, "create", by, {}, after)
    elif audit.diff(before, after) or before.keys() != after.keys():
        _log_group(group, "update", by, before, after)
    return group


@transaction.atomic
def delete_target_group(group: Criteria, *, by: Any) -> None:
    """Löschen und die Kriterien im Protokoll festhalten."""
    before = {key: value for key, value in criteria_snapshot(group).items() if value not in ("", None, [])}
    changes = audit.diff(before, dict.fromkeys(before), _labels(before))
    text = f"{_group_text(group)} gelöscht"
    action = f"{_group_action(group)}_delete"
    group.delete()
    audit.log(Area.EVENTS, action, text, actor=by, changes=changes)


def valid_field_criteria(department: Department | None, criteria: dict[str, Any] | None) -> dict[str, Any]:
    """Nur die wirksamen Feldregeln für den Veranstalter: aktive, geeignete Felder der Abteilung, ohne gelöschte
    Auswahlwerte. Vereinsveranstaltungen haben keine."""
    if department is None or not criteria:
        return {}
    keys = [int(key) for key in criteria if str(key).isdigit()]
    usable = department.fields.filter(pk__in=keys, is_active=True, type__in=targeting.CRITERIA_TYPES)
    fields = {field.pk: field for field in usable.prefetch_related("options")}
    result: dict[str, Any] = {}
    for key, rule in criteria.items():
        field = fields.get(int(key)) if str(key).isdigit() else None
        if field is None or not isinstance(rule, dict):
            continue
        options = {option.pk for option in field.options.all()}
        rule = copy.deepcopy(rule)
        if isinstance(rule.get("options"), list):
            rule["options"] = [pk for pk in rule["options"] if pk in options]
        if targeting.valid_rule(field, rule, options):
            result[str(field.pk)] = rule
    return result


def _copy[C: Criteria](source: Criteria, target: C) -> C:
    """Kriterien kopieren und speichern; die Kopie ist unabhängig vom Original und übernimmt nur wirksame
    Feldregeln."""
    target.min_age, target.max_age = source.min_age, source.max_age
    target.genders = list(source.genders or [])
    target.field_criteria = valid_field_criteria(criteria_department(target), source.field_criteria)
    target.save()
    target.departments.set(source.departments.all())
    return target


@transaction.atomic
def customize_target_groups(occurrence: Occurrence, by: Any) -> None:
    """Eigene Zielgruppen für den Termin: Kopie der Zielgruppen der Veranstaltung."""
    # Bedingtes Update: Wer die Zeile nicht ändert (gleichzeitig oder veraltetes Objekt), kopiert nicht.
    changed = Occurrence.objects.filter(pk=occurrence.pk, custom_target_groups=False).update(custom_target_groups=True)
    occurrence.custom_target_groups = True
    if not changed:
        return
    for source in TargetGroup.objects.filter(event_id=occurrence.event_id).prefetch_related("departments"):
        _copy(source, OccurrenceTargetGroup(occurrence=occurrence, name=source.name))
    audit.log(Area.EVENTS, "target_groups_customize", f"Termin „{occurrence}“ hat eigene Zielgruppen", actor=by)


@transaction.atomic
def reset_target_groups(occurrence: Occurrence, by: Any) -> None:
    """„Wieder wie die Veranstaltung“: die eigenen Zielgruppen des Termins löschen."""
    if not occurrence.custom_target_groups:
        return
    occurrence.target_groups.all().delete()
    occurrence.custom_target_groups = False
    occurrence.save(update_fields=["custom_target_groups"])
    text = f"Termin „{occurrence}“ übernimmt wieder die Zielgruppen der Veranstaltung"
    audit.log(Area.EVENTS, "target_groups_reset", text, actor=by)


@transaction.atomic
def save_as_template(group: TargetGroup | OccurrenceTargetGroup, name: str, by: Any) -> TargetGroupTemplate:
    """Kriterien als Vorlage des Veranstalters speichern (Kopie)."""
    template = TargetGroupTemplate(department=criteria_department(group), name=name)
    template.full_clean()
    _copy(group, template)
    _log_group(template, "create", by, {}, criteria_snapshot(template))
    return template


@transaction.atomic
def apply_template(event: Event, template: TargetGroupTemplate, by: Any) -> TargetGroup:
    """Neue Zielgruppe der Veranstaltung aus der Vorlage (Kopie); nur Vorlagen desselben Veranstalters."""
    if template.department_id != event.department_id:
        raise ValidationError("Die Vorlage gehört zu einem anderen Veranstalter.")
    group = _copy(template, TargetGroup(event=event, name=template.name))
    _log_group(group, "create", by, {}, criteria_snapshot(group))
    return group


# Angaben bei der Anmeldung


def _field_names(fields: Any) -> list[str]:
    return sorted(field.label for field in fields)


@transaction.atomic
def set_registration_fields(event: Event, fields: list[FieldDefinition], *, by: Any) -> None:
    """Abgefragte Abteilungsfelder festlegen: nur aktive Felder der veranstaltenden Abteilung; Vereinsveranstaltungen
    haben keine (sonst ``ValidationError``). Bisher gewählte, inzwischen deaktivierte Felder bleiben stehen."""
    if fields and event.department_id is None:
        raise ValidationError("Vereinsveranstaltungen fragen keine Abteilungsfelder ab.")
    if any(field.department_id != event.department_id or not field.is_active for field in fields):
        raise ValidationError("Nur aktive Felder der veranstaltenden Abteilung lassen sich abfragen.")
    current = list(event.registration_fields.all())
    kept = [field for field in current if not field.is_active]
    wanted = {field.pk: field for field in [*fields, *kept]}
    before = _field_names(current)
    after = _field_names(wanted.values())
    if before == after and {field.pk for field in current} == set(wanted):
        return
    event.registration_fields.set(list(wanted.values()))
    changes = {"Abgefragte Abteilungsfelder": [", ".join(before), ", ".join(after)]}
    audit.log(Area.EVENTS, "event_update", f"{_event_text(event)} geändert", actor=by, changes=changes)


QUESTION_FIELDS = ("label", "type", "options", "required")


def question_snapshot(question: EventQuestion) -> dict[str, Any]:
    values = audit.snapshot(question, QUESTION_FIELDS)
    values["options"] = ", ".join(question.options or [])
    return values


@transaction.atomic
def save_question(question: EventQuestion, before: dict[str, Any], *, by: Any) -> EventQuestion:
    """Eigene Frage anlegen (``before`` leer) oder ändern und protokollieren. Bisherige Antworten bleiben, wie sie
    sind."""
    question.full_clean()
    question.save()
    after = question_snapshot(question)
    changes = audit.diff(before, after, audit.labels_for(EventQuestion, QUESTION_FIELDS))
    if before and not changes:
        return question
    action, verb = ("event_question_update", "geändert") if before else ("event_question_create", "angelegt")
    text = f"Frage „{question}“ von {_event_text(question.event)} {verb}"
    audit.log(Area.EVENTS, action, text, actor=by, changes=changes)
    return question


@transaction.atomic
def delete_question(question: EventQuestion, *, by: Any) -> None:
    """Frage löschen; Antworten an Teilnahmen bleiben gespeichert, erscheinen aber nicht mehr."""
    text = f"Frage „{question}“ von {_event_text(question.event)} gelöscht"
    question.delete()
    audit.log(Area.EVENTS, "event_question_delete", text, actor=by)


# Auskunft (Spec 7, Ruling R30)


def _moment(value: datetime | None) -> str | None:
    return timezone.localtime(value).isoformat() if value else None


# Weitere Teile der Auskunft, die andere Apps anmelden (Etappe 3: Stundensätze, Abrechnungen); ``events`` kennt sie
# nicht. Name → Funktion, die die Daten der Person liefert.
_exports: dict[str, Callable[[Any], Any]] = {}


def register_export(name: str, func: Callable[[Any], Any]) -> None:
    """Teil der Auskunft anmelden (in ``AppConfig.ready``); ``export_person`` hängt ihn unter ``name`` an. Erneutes
    Anmelden unter demselben Namen ersetzt den Teil."""
    _exports[name] = func


def export_person(person: Any) -> dict[str, Any]:
    """Daten der Person aus den Veranstaltungen für die Auskunft: Teilnahmen (Termin, Veranstaltung, Status, Funktion,
    Angaben, Hinweis, bestätigte Stunden), Favoriten, Kalender-Abos (ohne Schlüssel; eigene und die für diese Person)
    und Gastdaten (ohne den Schlüssel der Gast-Seite, ``None`` ohne Gastdaten); feste Zahl Abfragen. Dazu die
    angemeldeten Teile (``register_export``) unter ihrem Namen."""
    rows = list(
        Participation.objects.filter(person=person)
        .select_related("occurrence__event__department", "function")
        .order_by("occurrence__starts_at", "pk")
    )
    sources = registration.answer_sources(rows)
    favorites = EventFavorite.objects.filter(person=person).select_related("event__department").order_by("pk")
    profile = GuestProfile.objects.filter(person=person).first()
    feeds = (
        CalendarFeed.objects.filter(Q(person=person) | Q(user__person=person)).select_related("person").order_by("pk")
    )
    return {
        "Teilnahmen": [
            {
                "Veranstaltung": row.occurrence.event.title,
                "Veranstalter": _organizer_text(row.occurrence.event.department),
                "Beginn": _moment(row.occurrence.starts_at),
                "Ende": _moment(row.occurrence.ends_at),
                "Status": row.get_status_display(),
                "Funktion": row.function.name if row.function else None,
                "Außerhalb der Zielgruppe": row.off_target,
                "Angaben": dict(registration.answer_texts(row, sources)),
                "Hinweis": row.note,
                "Angemeldet am": _moment(row.registered_at),
                "Bestätigte Minuten": row.minutes,
                "Stunden bestätigt am": _moment(row.confirmed_at),
            }
            for row in rows
        ],
        "Favoriten": [
            {
                "Veranstaltung": favorite.event.title,
                "Veranstalter": _organizer_text(favorite.event.department),
                "Angelegt": _moment(favorite.created_at),
            }
            for favorite in favorites
        ],
        "Kalender-Abos": [
            {
                "Für": str(feed.person),
                "Erzeugt am": _moment(feed.created_at),
                "Zuletzt abgerufen": _moment(feed.last_fetched_at),
            }
            for feed in feeds
        ],
        "Gastdaten": _guest_export(profile) if profile else None,
        **{name: func(person) for name, func in list(_exports.items())},
    }


def _guest_export(profile: GuestProfile) -> dict[str, Any]:
    return {
        "Heimatverein": profile.home_club,
        "Notfallkontakt": profile.emergency_contact,
        "Erziehungsberechtigte": profile.guardians,
        "Datenschutzhinweis zugestimmt am": _moment(profile.consent_at),
        "Bestätigt am": _moment(profile.confirmed_at),
        "Über den Anmeldelink": profile.via_link,
        "Angelegt": _moment(profile.created_at),
    }
