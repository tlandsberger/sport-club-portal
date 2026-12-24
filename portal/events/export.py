"""Excel-Export für Termine und Veranstaltungen (Spec 6.12, 7).

Die Arbeitsmappen entstehen nur im Speicher. Inhalt und Reihenfolge kommen aus der Teilnehmerliste
(``participants``); Notfallkontakte stehen nur im Export eines Termins. Rechte prüft der Aufrufer
(``participants.can_see_participants`` bzw. ``rights.can_manage_events``). Jede Zelle mit Text ist ausdrücklich Text,
damit Eingaben wie ``=…`` nie als Formel gelten (``portal.core.xlsx``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date
from typing import Any

from django.utils import timezone
from django.utils.text import slugify
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from portal.core import audit
from portal.core.models import Area
from portal.core.xlsx import CONTENT_TYPE as CONTENT_TYPE
from portal.core.xlsx import save, write

from . import participants, schedules
from .models import Event, Occurrence, ParticipationStatus

MARKS = {ParticipationStatus.REGISTERED: "x", ParticipationStatus.WAITLIST: "W"}


def _when(occurrence: Occurrence) -> str:
    return f"{timezone.localtime(occurrence.starts_at):%d.%m.%Y %H:%M}"


def _lines(pairs: Sequence[tuple[str, str]]) -> str:
    return "\n".join(f"{label}: {text}" for label, text in pairs)


def occurrence_filename(occurrence: Occurrence) -> str:
    day = timezone.localtime(occurrence.starts_at).date().isoformat()
    return f"teilnehmer-{day}-{slugify(occurrence.event.title) or 'veranstaltung'}.xlsx"


def event_filename(event: Event) -> str:
    return f"veranstaltung-{slugify(event.title) or event.pk}.xlsx"


def _emergency(entry: participants.Participant) -> str:
    """Wie die Spalte „Notfallkontakt“ der Teilnehmerliste."""
    lines = [f"Telefon: {entry.phone}"] if entry.phone else []
    if entry.emergency_contact:
        lines.append(entry.emergency_contact)
    if entry.guardians:
        lines.append(f"Erziehungsberechtigte: {entry.guardians}")
    lines += [f"{name}: {contact}" if contact else name for name, contact in entry.contacts]
    return "\n".join(lines)


def _marks(entry: participants.Participant) -> str:
    """Die Kennzeichen neben dem Status in der Teilnehmerliste."""
    marks = {"Gast": entry.guest, "Ausnahme": entry.exception, "außerhalb der Zielgruppe": entry.off_target}
    return ", ".join(label for label, shown in marks.items() if shown)


def occurrence_xlsx(occurrence: Occurrence) -> bytes:
    """Teilnehmerliste eines Termins: dieselben Personen, Reihenfolge und Angaben wie auf der Seite."""
    definitions = participants.criteria_fields(occurrence.event.department_id)
    rows: list[list[Any]] = [
        ["Name", "Jahrgang", "Heimatverein", "Status", "Funktion", "Merkmale", "Angaben"]
        + [definition.label for definition in definitions]
        + ["Hinweis", "Notfallkontakt"]
    ]
    for entry in participants.participants(occurrence):
        rows.append(
            [entry.name, entry.birth_year, entry.home_club, entry.status, entry.function, _marks(entry)]
            + [_lines(entry.answers)]
            + [entry.values.get(definition.pk, "") for definition in definitions]
            + [entry.note, _emergency(entry)]
        )
    book = Workbook()
    sheet: Worksheet = book.active
    sheet.title = "Teilnehmer"
    write(sheet, rows)
    return save(book)


def event_xlsx(event: Event, first: date | None, last: date | None) -> bytes:
    """Blätter „Teilnahmen“ und „Anwesenheit“ über die nicht abgesagten Termine im Zeitraum (ohne Angabe: alle);
    feste Zahl Abfragen."""
    schedules.ensure_generated()
    query = event.occurrences.filter(cancelled_at__isnull=True)
    if first is not None:
        query = query.filter(starts_at__date__gte=first)
    if last is not None:
        query = query.filter(starts_at__date__lte=last)
    occurrences = list(query.order_by("starts_at", "pk"))
    found = participants.participants_by_occurrence(event, occurrences)

    definitions = participants.criteria_fields(event.department_id)
    lines: list[list[Any]] = [
        ["Termin", "Name", "Jahrgang", "Status", "Funktion", "Angaben"] + [item.label for item in definitions]
    ]
    people: dict[int, participants.Participant] = {}
    marks: dict[tuple[int, int], str] = {}
    counts: Counter[int] = Counter()  # angemeldete Teilnehmer je Termin, ohne Übungsleiter
    for occurrence in occurrences:
        for entry in found.get(occurrence.pk, []):
            lines.append(
                [_when(occurrence), entry.name, entry.birth_year, entry.status, entry.function, _lines(entry.answers)]
                + [entry.values.get(item.pk, "") for item in definitions]
            )
            people[entry.person.pk] = entry
            marks[entry.person.pk, occurrence.pk] = MARKS.get(ParticipationStatus(entry.participation.status), "")
            if entry.participation.status == ParticipationStatus.REGISTERED and not entry.function:
                counts[occurrence.pk] += 1

    attendance: list[list[Any]] = [["Name", "Jahrgang"] + [_when(occurrence) for occurrence in occurrences]]
    ordered = sorted(people.items(), key=lambda item: (item[1].person.last_name, item[1].person.first_name, item[0]))
    for person_id, entry in ordered:
        attendance.append(
            [entry.name, entry.birth_year] + [marks.get((person_id, occurrence.pk), "") for occurrence in occurrences]
        )
    attendance.append(["Anzahl Teilnehmer", None] + [counts[occurrence.pk] for occurrence in occurrences])

    book = Workbook()
    sheet: Worksheet = book.active
    sheet.title = "Teilnahmen"
    write(sheet, lines)
    write(book.create_sheet("Anwesenheit"), attendance)
    return save(book)


def log_occurrence_export(occurrence: Occurrence, by: Any) -> None:
    text = f"Teilnehmerliste exportiert: {occurrence.event.title} am {_when(occurrence)}"
    audit.log(Area.EVENTS, "export", text, actor=by)


def log_event_export(event: Event, first: date | None, last: date | None, by: Any) -> None:
    parts = [f"ab {first:%d.%m.%Y}" if first else "", f"bis {last:%d.%m.%Y}" if last else ""]
    period = " ".join(part for part in parts if part) or "alle Termine"
    audit.log(Area.EVENTS, "export", f"Veranstaltung exportiert: {event.title} ({period})", actor=by)
