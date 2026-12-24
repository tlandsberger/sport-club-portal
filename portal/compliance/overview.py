"""Übersicht eines Veranstalters (Spec 5.6): je aktiver Vorlage die Zahlen und die Personen mit Stand. Wer die Seite
sieht, regelt ``rights.can_manage_templates``; Aktionen bekommen nur Prüfer (``rights.ReviewScope``), Administratoren
sehen nur."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import partial
from typing import Any

from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department
from portal.people.models import Person

from . import audience, consents, rights, status
from .models import ConsentRecord, Kind, Template


@dataclass
class Counts:
    open: int = 0
    pending: int = 0
    expiring: int = 0
    valid: int = 0
    rejected: int = 0
    granted: int = 0
    declined: int = 0


@dataclass
class Line:
    entry: status.Entry
    may_record: bool
    # Nur Einwilligungen: der Eintrag zum Stand (bei „offen“ der jüngste, nicht mehr gültige) und seine Bezeichnung.
    record: ConsentRecord | None = None
    label: str = ""


@dataclass
class Row:
    template: Template
    counts: Counts = field(default_factory=Counts)
    persons: list[Line] = field(default_factory=list)
    # Nur Einwilligungen: erteilt, aber nicht mehr abgefragt (nicht in den Zahlen), nur für den Papier-Widerruf.
    retired: list[Line] = field(default_factory=list)


def rows(
    user: Any,
    department: Department | None,
    today: date | None = None,
    *,
    organizers: Sequence[Department | None] | None = None,
) -> list[Row]:
    """Aktive Vorlagen des Veranstalters nach Art und Namen, Einwilligungen zuletzt; bei Abteilungen danach die
    Vereinsvorlagen, begrenzt auf die Personen der Abteilung (mehr geht sie nichts an): bei Erklärungen und Nachweisen
    auf deren Übungsleiter, bei Einwilligungen auf Übungsleiter, Mitglieder und Gäste. Geltende Einwilligungen, die
    nicht mehr abgefragt werden, stehen je Vorlage gesondert (``Row.retired``), sonst hätte die Leitung keinen Weg zum
    Widerruf; inaktive Vorlagen erscheinen nur mit solchen. Feste Zahl Abfragen.

    ``organizers`` (nur mit ``department=None``, Verein mit allen Abteilungen): die Vorlagen dieser Veranstalter
    (``None`` für den Verein) ohne Begrenzung, in ihrer Reihenfolge."""
    today = today or timezone.localdate()
    if organizers is not None:
        order = {(item.pk if item else None): index for index, item in enumerate(organizers)}
        wanted = Q(department__in=[key for key in order if key is not None])
        if None in order:
            wanted |= Q(department__isnull=True)
    else:
        order = {}
        wanted = Q(department=department)
        if department is not None:
            wanted |= Q(department__isnull=True)
    templates = sorted(
        Template.objects.filter(wanted, Q(is_active=True) | Q(kind=Kind.CONSENT))
        .select_related("department")
        .order_by("kind", "name", "pk"),
        key=lambda t: (
            order.get(t.department_id, 0),
            department is not None and t.department_id is None,
            t.kind == Kind.CONSENT,
        ),
    )
    found = {template.pk: Row(template) for template in templates}
    entries = status.for_templates(templates, today) if templates else []
    _trainer_lines(user, department, today, found, [e for e in entries if e.template.kind != Kind.CONSENT])
    consent_templates = [t for t in templates if t.kind == Kind.CONSENT]
    asked = [e for e in entries if e.template.kind == Kind.CONSENT]
    _consent_lines(user, department, today, found, consent_templates, asked)
    return [row for row in found.values() if row.template.is_active or row.retired]


def _add(row: Row, line: Line) -> None:
    name = line.entry.state.value
    setattr(row.counts, name, getattr(row.counts, name) + 1)
    row.persons.append(line)


def _trainer_lines(
    user: Any, department: Department | None, today: date, found: dict[int, Row], entries: list[status.Entry]
) -> None:
    if not entries:
        return
    scope = rights.ReviewScope.of(user)
    if scope is not None and not scope.any:
        scope = None
    restricted = department is not None and any(e.template.department_id is None for e in entries)
    organizers = audience.organizers_of(today, {e.person.pk for e in entries}) if scope or restricted else {}
    for entry in entries:
        if (
            department is not None
            and entry.template.department_id is None
            and department.pk not in organizers.get(entry.person.pk, set())
        ):
            continue
        may_record = scope is not None and scope.allows(
            entry.template, entry.person.pk, rights.organizers_in(organizers, entry.person.pk)
        )
        _add(found[entry.template.pk], Line(entry, may_record))


def _consent_lines(
    user: Any,
    department: Department | None,
    today: date,
    found: dict[int, Row],
    templates: list[Template],
    entries: list[status.Entry],
) -> None:
    if not templates:
        return
    standing = consents.standing_grants(templates)
    asked = {(e.template.pk, e.person.pk) for e in entries}
    gone = {key: record for key, record in standing.items() if key not in asked}
    if not entries and not gone:
        return
    scope = rights.ConsentScope.of(user)
    person_ids = {e.person.pk for e in entries} | {person_id for _, person_id in gone}
    restricted = any(t.department_id is None for t in templates) and (department is not None or not scope.club)
    groups = audience.groups(rights.DEPARTMENT_RELATIONS, today, person_ids) if restricted else audience.Groups()
    histories = consents.histories(person_ids, templates)

    def visible(template: Template, person_id: int) -> bool:
        """Auf der Seite einer Abteilung bei Vereinsvorlagen nur ihre Personen."""
        if department is None or template.department_id is not None:
            return True
        return department.pk in groups.departments_of(person_id)

    def may_record(template: Template, person_id: int) -> bool:
        return scope.allows(template, partial(groups.departments_of, person_id))

    for entry in entries:
        if not visible(entry.template, entry.person.pk):
            continue
        line = Line(entry, may_record(entry.template, entry.person.pk))
        given = histories.get((entry.person.pk, entry.template.pk), [])
        record_pk = entry.answer.pk if entry.answer else None
        latest = next((row for row in given if row.record.pk == record_pk), given[0] if given else None)
        line.record = latest.record if latest else None
        line.label = latest.label if latest and entry.state != status.State.OPEN else "offen"
        _add(found[entry.template.pk], line)

    if not gone:
        return
    # Nur wer heute Bezug und Recht hat, sieht die Person noch (Ausgetretene verschwinden für die übrigen).
    persons = Person.objects.filter(pk__in={person_id for _, person_id in gone})
    for person in persons:
        for template in templates:
            record = gone.get((template.pk, person.pk))
            if record is None or not visible(template, person.pk) or not may_record(template, person.pk):
                continue
            entry = status.Entry(template, person, status.State.GRANTED, None, record)
            found[template.pk].retired.append(Line(entry, True, record, "eingewilligt"))
