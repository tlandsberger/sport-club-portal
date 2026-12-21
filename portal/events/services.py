"""Fachlogik der Veranstaltungen: Kataloge (Arten und Funktionen), Veranstaltungen, Zeitpläne und Termine.

Rechte prüfen die Views (``rights.py``). ``by`` ist der handelnde Benutzer.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any, Literal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, QuerySet
from django.forms import ModelForm
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area

from . import hooks, schedules
from .models import CatalogEntry, Event, EventFunction, EventType, Occurrence, Schedule


class InUseError(Exception):
    """Der Eintrag wird verwendet und lässt sich nur deaktivieren."""


def type_usage(event_type: EventType) -> int:
    """Zahl der Veranstaltungen mit dieser Art."""
    return event_type.events.count()


def type_usage_map(types: QuerySet[EventType]) -> dict[int, int]:
    """``type_usage`` für viele Arten in einer Abfrage."""
    return dict(types.annotate(used=Count("events")).values_list("pk", "used"))


def function_usage(function: EventFunction) -> int:
    """Zahl der Verwendungen einer Funktion. Es gibt noch keine Modelle, die Funktionen verwenden."""
    return 0


def usage_map(model: type[CatalogEntry], entries: QuerySet[Any]) -> dict[int, int]:
    """Verwendungen je Eintrag für die Katalogliste, ohne Abfrage je Zeile."""
    if model is EventType:
        return type_usage_map(entries)
    return {entry.pk: function_usage(entry) for entry in entries}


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
    if usage(entry):
        raise InUseError(f"„{entry}“ wird verwendet. Du kannst den Eintrag nur deaktivieren.")
    action, text = f"{_key(entry)}_delete", f"{_describe(entry)} gelöscht"
    entry.delete()
    audit.log(Area.EVENTS, action, text, actor=actor)


# Veranstaltungen, Zeitpläne, Termine

EVENT_FIELDS = (
    "title",
    "event_type",
    "location",
    "location_url",
    "description",
    "capacity",
    "trainers_count",
    "target_mode",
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
) -> Event:
    """Veranstaltung mit ihren Terminen anlegen: einmalig (``once``: ``date``, ``start_time``, ``end_time``),
    wiederkehrend (``weekly``: ``weekdays`` und die übrigen Felder des Zeitplans, je Wochentag einer) oder später.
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
    return event


@transaction.atomic
def update_event(event: Event, before: dict[str, Any], *, by: Any) -> None:
    """Geänderte Veranstaltung speichern; ``before`` ist der ``event_snapshot`` vor der Änderung."""
    event.full_clean()
    event.save()
    after = event_snapshot(event)
    if audit.diff(before, after):
        _log("event_update", f"{_event_text(event)} geändert", by, before, after, Event)


@transaction.atomic
def delete_event(event: Event, by: Any) -> None:
    """Veranstaltung mit Zeitplänen und Terminen löschen."""
    text = f"{_event_text(event)} gelöscht"
    event.delete()
    audit.log(Area.EVENTS, "event_delete", text, actor=by)


@transaction.atomic
def save_schedule(schedule: Schedule, before: dict[str, Any], *, by: Any) -> list[Occurrence]:
    """Zeitplan anlegen (``before`` leer) oder ändern und die Termine erzeugen. Liefert die zukünftigen Termine, die
    eine Änderung nicht ersetzen konnte."""
    schedule.full_clean()
    is_new = schedule.pk is None
    schedule.save()
    after = schedule_snapshot(schedule)
    if is_new:
        _log("schedule_create", f"Zeitplan für {_event_text(schedule.event)} angelegt", by, {}, after, Schedule)
        schedules.generate(schedule)
        return []
    if not audit.diff(before, after):
        return []
    _log("schedule_update", f"Zeitplan für {_event_text(schedule.event)} geändert", by, before, after, Schedule)
    return schedules.regenerate(schedule)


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


def _cancel(occurrence: Occurrence, by: Any, reason: str) -> bool:
    if occurrence.is_cancelled:
        return False
    occurrence.cancelled_at = timezone.now()
    occurrence.cancel_reason = reason
    occurrence.save(update_fields=["cancelled_at", "cancel_reason"])
    changes = {"Grund": ["", reason]} if reason else {}
    audit.log(Area.EVENTS, "occurrence_cancel", f"Termin „{occurrence}“ abgesagt", actor=by, changes=changes)
    return True


def cancel(occurrence: Occurrence, by: Any, *, reason: str = "", notify: bool = True) -> None:
    with transaction.atomic():
        done = _cancel(occurrence, by, reason)
    if done and notify:
        hooks.emit("cancelled", occurrence=occurrence, by=by)


def cancel_range(event: Event, first: date, last: date, by: Any, *, reason: str = "") -> int:
    """Alle noch nicht beendeten Termine vom ``first`` bis ``last`` absagen; liefert ihre Zahl."""
    with transaction.atomic():
        found = event.occurrences.filter(
            cancelled_at__isnull=True,
            ends_at__gt=timezone.now(),
            starts_at__gte=schedules.local_datetime(first, time.min),
            starts_at__lte=schedules.local_datetime(last, time.max),
        ).select_related("event")
        cancelled = [occurrence for occurrence in found if _cancel(occurrence, by, reason)]
    for occurrence in cancelled:
        hooks.emit("cancelled", occurrence=occurrence, by=by)
    return len(cancelled)


def uncancel(occurrence: Occurrence, by: Any) -> None:
    """Die Absage zurücknehmen: Der Termin findet statt."""
    with transaction.atomic():
        if not occurrence.is_cancelled:
            return
        occurrence.cancelled_at = None
        occurrence.cancel_reason = ""
        occurrence.save(update_fields=["cancelled_at", "cancel_reason"])
        audit.log(Area.EVENTS, "occurrence_uncancel", f"Termin „{occurrence}“ findet statt", actor=by)
    if _not_over(occurrence):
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
