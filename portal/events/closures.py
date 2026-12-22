"""Ferien und Feiertage (Spec 6.8): Einträge mit Zeiträumen je Veranstalter, iCal-Import und Abgleich mit den Terminen.

Abgleich: Kommende Termine eines Zeitplans, die in einen Zeitraum eines gewählten Eintrags fallen, werden abgesagt und
merken sich den Zeitraum (``Occurrence.closure_period``); fällt er weg, finden sie wieder statt. Von Hand abgesagte
Termine, solche mit „Findet doch statt“ (``closure_exempt``) und von der Leitung geänderte oder verlegte
(``is_modified``, Ruling R31: bewusster Ersatztermin) werden nicht abgesagt. Statt einzelner Haken folgt je
Abgleich ein gebündeltes ``closures_changed``.

Rechte prüfen die Views (``rights.can_manage_events``). ``by`` ist der handelnde Benutzer.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, cast

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from icalendar import Calendar

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area

from . import hooks, services
from . import schedules as schedule_service
from .models import Closure, ClosurePeriod, Occurrence, Schedule

MAX_BYTES = 1024 * 1024
MAX_ROWS = 1000
HOLIDAYS = "Feiertage"
_YEAR = re.compile(r"\b(?:19|20)\d\d(?:\s*[/–-]\s*(?:(?:19|20)?\d\d))?\b")
_PUNCTUATION = " -–,;:()[]/"


class ClosureFileError(Exception):
    """Die Datei lässt sich nicht als Kalender lesen; die Meldung ist für die Oberfläche."""


@dataclass(frozen=True)
class Row:
    """Ein Zeitraum aus dem Kalender, ``first`` bis ``last`` einschließlich."""

    name: str
    first: date
    last: date
    uid: str = ""
    recurring: bool = field(default=False, compare=False)  # mit Wiederholungsregel, die nicht ausgerollt wird


@dataclass
class Item:
    row: Row
    closure_name: str
    period: ClosurePeriod | None = None


@dataclass
class Preview:
    new: list[Item] = field(default_factory=list)
    changed: list[Item] = field(default_factory=list)
    existing: list[Item] = field(default_factory=list)

    @property
    def recurring(self) -> list[str]:
        """Namen der Einträge, deren Wiederholungen nicht übernommen werden."""
        items = [*self.new, *self.changed, *self.existing]
        return sorted({item.row.name for item in items if item.row.recurring})


# Import


def _local(value: date | datetime) -> datetime | date:
    if isinstance(value, datetime) and timezone.is_aware(value):
        return timezone.localtime(value)
    return value


def _range(component: Any) -> tuple[date, date] | None:
    """Erster und letzter Tag eines Kalendereintrags; das Ende im Kalender zählt nicht mehr dazu."""
    start = getattr(component.get("DTSTART"), "dt", None)
    if not isinstance(start, date):
        return None
    end = getattr(component.get("DTEND"), "dt", None)
    duration = getattr(component.get("DURATION"), "dt", None)
    if end is None and isinstance(duration, timedelta):
        end = start + duration
    start = _local(start)
    first = start.date() if isinstance(start, datetime) else start
    if not isinstance(end, date):
        return first, first
    end = _local(end)
    if not isinstance(end, datetime):
        last = end - timedelta(days=1)
    elif end.time() == time.min:
        last = end.date() - timedelta(days=1)
    else:
        last = end.date()
    return first, max(first, last)


def parse(data: bytes) -> list[Row]:
    """Zeiträume aus einer iCal-Datei. Einträge ohne Namen oder Beginn und abgesagte werden übersprungen;
    Wiederholungsregeln (``RRULE``) werden nicht ausgerollt, es zählt der erste Termin."""
    try:
        calendar = Calendar.from_ical(data)
        if calendar.name != "VCALENDAR":
            raise ValueError("kein Kalender")
        rows: dict[Row, None] = {}
        for component in calendar.walk("VEVENT"):
            name = " ".join(str(component.get("SUMMARY", "")).split())[:200]
            span = _range(component)
            if not name or span is None or str(component.get("STATUS", "")).upper() == "CANCELLED":
                continue
            uid = str(component.get("UID", ""))
            recurrence = getattr(component.get("RECURRENCE-ID"), "dt", None)
            if uid and recurrence is not None:
                uid = f"{uid}/{recurrence.isoformat()}"
            rows[Row(name, *span, uid[:255], component.get("RRULE") is not None)] = None
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError) as error:
        raise ClosureFileError("Die Datei lässt sich nicht als Kalender (iCal) lesen.") from error
    if not rows:
        raise ClosureFileError("Der Kalender enthält keine Einträge.")
    if len(rows) > MAX_ROWS:
        raise ClosureFileError(f"Der Kalender enthält mehr als {MAX_ROWS} Einträge.")
    return sorted(rows, key=lambda row: (row.first, row.last, row.name, row.uid))


def closure_name(name: str) -> str:
    """Eintrag, zu dem ein Kalendereintrag gehört: mit „ferien“ im Namen die Ferienart (ohne Jahr und ohne das, was
    danach steht, z. B. das Bundesland), sonst „Feiertage“."""
    if "ferien" not in name.casefold():
        return HOLIDAYS
    words = _YEAR.sub(" ", name).split()
    for index, word in enumerate(words):
        if "ferien" in word.casefold():
            return " ".join(words[: index + 1]).strip(_PUNCTUATION)[:100]
    return HOLIDAYS


def preview(department: Department | None, rows: list[Row]) -> Preview:
    """Neu, geändert oder schon vorhanden? Doppeltes erkennt die UID, sonst der Zeitraum im selben Eintrag."""
    periods = list(ClosurePeriod.objects.filter(closure__department=department).select_related("closure"))
    by_uid = {period.uid: period for period in reversed(periods) if period.uid}
    used: set[int] = set()
    matches: dict[int, ClosurePeriod] = {}

    def take(index: int, period: ClosurePeriod) -> None:
        matches[index] = period
        used.add(period.pk)

    for index, row in enumerate(rows):
        found = by_uid.get(row.uid) if row.uid else None
        if found is not None and found.pk not in used:
            take(index, found)
    for same_name in (True, False):  # zuerst gleicher Name, dann nur der Zeitraum
        for index, row in enumerate(rows):
            if index in matches:
                continue
            group = closure_name(row.name).casefold()
            for period in periods:
                if (
                    period.pk not in used
                    and (period.first, period.last) == (row.first, row.last)
                    and period.closure.name.casefold() == group
                    and (not same_name or period.name == row.name)
                ):
                    take(index, period)
                    break
    result = Preview()
    for index, row in enumerate(rows):
        match = matches.get(index)
        if match is None:
            result.new.append(Item(row, closure_name(row.name)))
            continue
        same = (match.name, match.first, match.last) == (row.name, row.first, row.last)
        (result.existing if same else result.changed).append(Item(row, match.closure.name, match))
    return result


def _range_text(first: date, last: date) -> str:
    return f"{first:%d.%m.%Y}" if first == last else f"{first:%d.%m.%Y}–{last:%d.%m.%Y}"


def _organizer_text(department: Department | None) -> str:
    return f"Abteilung {department}" if department else "Verein"


def _closure_text(closure: Closure) -> str:
    return f"„{closure.name}“ ({_organizer_text(closure.department)})"


def _closure_for(department: Department | None, name: str, by: Any) -> Closure:
    found = Closure.objects.filter(department=department, name__iexact=name).first()
    if found is not None:
        return found
    closure = Closure(department=department, name=name)
    closure.full_clean()
    closure.save()
    audit.log(Area.EVENTS, "closure_create", f"Ferien-Eintrag {_closure_text(closure)} angelegt", actor=by)
    return closure


@transaction.atomic
def import_rows(department: Department | None, rows: list[Row], by: Any) -> int:
    """Neue und geänderte Zeiträume übernehmen und die Termine abgleichen; liefert ihre Zahl."""
    found = preview(department, rows)
    changes: dict[str, Any] = {}
    for item in found.new:
        row = item.row
        closure = _closure_for(department, item.closure_name, by)
        ClosurePeriod.objects.create(closure=closure, name=row.name, first=row.first, last=row.last, uid=row.uid)
        changes[row.name] = [None, _range_text(row.first, row.last)]
    for items, changed in ((found.changed, True), (found.existing, False)):
        for item in items:
            row = item.row
            period = cast(ClosurePeriod, item.period)
            if changed:
                changes[row.name] = [
                    f"{period.name}, {_range_text(period.first, period.last)}",
                    f"{row.name}, {_range_text(row.first, row.last)}",
                ]
            values = (row.name, row.first, row.last, row.uid or period.uid)
            if (period.name, period.first, period.last, period.uid) != values:
                period.name, period.first, period.last, period.uid = values
                period.save()
    count = len(found.new) + len(found.changed)
    if count:
        text = (
            f"Ferien und Feiertage importiert ({_organizer_text(department)}): "
            f"{len(found.new)} neu, {len(found.changed)} geändert"
        )
        audit.log(Area.EVENTS, "closure_import", text, actor=by, changes=changes)
        sync(by=by)
    return count


# Pflege


@transaction.atomic
def add_period(
    department: Department | None, closure_name: str, name: str, first: date, last: date, by: Any
) -> ClosurePeriod:
    """Zeitraum von Hand anlegen; den Eintrag ``closure_name`` des Veranstalters gibt es danach."""
    closure = _closure_for(department, closure_name.strip(), by)
    period = ClosurePeriod(closure=closure, name=name, first=first, last=last)
    period.full_clean()
    period.save()
    text = f"Zeitraum „{name}“ ({_range_text(first, last)}) in {_closure_text(closure)} angelegt"
    audit.log(Area.EVENTS, "closure_period_create", text, actor=by)
    sync(by=by)
    return period


def _log_period_delete(period: ClosurePeriod, by: Any) -> None:
    text = (
        f"Zeitraum „{period.name}“ ({_range_text(period.first, period.last)}) aus "
        f"{_closure_text(period.closure)} gelöscht"
    )
    audit.log(Area.EVENTS, "closure_period_delete", text, actor=by)


@transaction.atomic
def delete_periods(periods: Iterable[ClosurePeriod], by: Any) -> None:
    """Zeiträume löschen; ihretwegen ausgefallene kommende Termine finden wieder statt."""
    periods = list(periods)
    removed = {period.pk for period in periods}
    sync(by=by, removed=removed)  # vor dem Löschen: danach wüsste niemand mehr, warum die Termine ausfallen
    for period in periods:
        _log_period_delete(period, by)
    ClosurePeriod.objects.filter(pk__in=removed).delete()


@transaction.atomic
def delete_closure(closure: Closure, by: Any) -> None:
    """Eintrag mit seinen Zeiträumen löschen; Zeitpläne verlieren ihn."""
    sync(by=by, removed=set(closure.periods.values_list("pk", flat=True)))
    text = f"Ferien-Eintrag {_closure_text(closure)} gelöscht"
    closure.delete()
    audit.log(Area.EVENTS, "closure_delete", text, actor=by)


# Zeitpläne und Termine


def assign(schedule: Schedule, closures: Iterable[Closure], by: Any) -> bool:
    """„Fällt aus in“ speichern (ohne Abgleich): nur Einträge des Vereins und des Veranstalters. Liefert, ob sich
    etwas geändert hat."""
    wanted = list(closures)
    department_id = schedule.event.department_id
    if any(closure.department_id not in (None, department_id) for closure in wanted):
        raise ValidationError("Nur Einträge des Vereins und der eigenen Abteilung lassen sich wählen.")
    current = list(schedule.closures.all())
    if {closure.pk for closure in current} == {closure.pk for closure in wanted}:
        return False
    schedule.closures.set(wanted)
    changes = {
        "Fällt aus in": [
            ", ".join(sorted(closure.name for closure in current)),
            ", ".join(sorted(closure.name for closure in wanted)),
        ]
    }
    text = f"Zeitplan „{schedule}“ von Veranstaltung „{schedule.event}“ geändert"
    audit.log(Area.EVENTS, "schedule_closures", text, actor=by, changes=changes)
    return True


@transaction.atomic
def set_schedule_closures(schedule: Schedule, closures: Iterable[Closure], by: Any) -> None:
    if assign(schedule, closures, by):
        sync([schedule], by=by)


@transaction.atomic
def sync(schedules: Iterable[Schedule] | None = None, by: Any = None, *, removed: Collection[int] = ()) -> None:
    """Kommende Termine mit den Zeiträumen abgleichen: alle oder die der Zeitpläne ``schedules``. ``removed``: IDs
    von Zeiträumen, die gleich gelöscht werden. Termine deaktivierter Abteilungen bleiben, wie sie sind; nur wegen
    ``removed`` abgesagte werden auch dort zurückgenommen (ohne Haken), sonst blieben sie für immer abgesagt."""
    active = Q(event__department__isnull=True) | Q(event__department__is_active=True)
    found = (
        Occurrence.objects.filter(starts_at__gt=timezone.now())
        .filter(active | Q(closure_period__in=removed))
        .select_related("event__department", "closure_period__closure")
        .order_by("starts_at", "pk")
    )
    if schedules is None:
        found = found.filter(Q(schedule__isnull=False) | Q(closure_period__isnull=False))
    else:
        found = found.filter(schedule__in=list(schedules))
    occurrences = list(found)
    periods = schedule_service.closure_periods({item.schedule_id for item in occurrences if item.schedule_id})
    cancelled: list[tuple[Occurrence, str, str]] = []
    restored: list[tuple[Occurrence, str, str]] = []
    for occurrence in occurrences:
        current = occurrence.closure_period
        if occurrence.schedule_id is not None:
            candidates = periods.get(occurrence.schedule_id, [])
        else:  # Zeitplan gelöscht: nur noch der gemerkte Zeitraum zählt
            candidates = [current] if current else []
        candidates = [period for period in candidates if period.pk not in removed]
        if current in candidates:  # der gemerkte Zeitraum hat Vorrang, solange er passt
            candidates.insert(0, current)
        day = timezone.localdate(occurrence.starts_at)
        period = schedule_service.covering(candidates, day)
        if current is None:
            if period and not (occurrence.is_cancelled or occurrence.closure_exempt or occurrence.is_modified):
                services.cancel(occurrence, by, reason=period.name, notify=False, closure_period=period)
                cancelled.append((occurrence, period.closure.name, period.name))
        elif period is None:
            department = occurrence.event.department
            if department is None or department.is_active:
                restored.append((occurrence, current.closure.name, current.name))
            services.uncancel(occurrence, by, notify=False)
        elif (period.pk, period.name) != (current.pk, occurrence.cancel_reason):
            occurrence.closure_period, occurrence.cancel_reason = period, period.name
            occurrence.save(update_fields=["closure_period", "cancel_reason"])
    if cancelled or restored:
        hooks.emit("closures_changed", cancelled=cancelled, restored=restored, by=by)


def exempt(occurrence: Occurrence, by: Any) -> None:
    """„Findet doch statt“: Die Absage zurücknehmen. Gilt für den Termin ein Zeitraum, nimmt ihn künftig kein
    Abgleich mehr auf."""
    if not occurrence.is_cancelled:
        return
    affected = occurrence.closure_period_id is not None
    if not affected and occurrence.schedule_id is not None:
        periods = schedule_service.closure_periods([occurrence.schedule_id]).get(occurrence.schedule_id, [])
        affected = schedule_service.covering(periods, timezone.localdate(occurrence.starts_at)) is not None
    services.uncancel(occurrence, by, exempt=affected)
