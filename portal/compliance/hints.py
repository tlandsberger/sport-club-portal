"""Hinweise statt Sperren (Spec 5.6): welche Erklärungen und Nachweise fehlen. Angemeldet beim Einteilen
(``events.trainers``) und beim Einreichen (``billing.services``); wer den Hinweis sieht, regeln diese."""

from __future__ import annotations

from collections.abc import Sequence

from portal.club.models import Department
from portal.events.models import Event
from portal.people.models import Person

from . import status

# Eingereichtes wartet auf die Prüfung, Ablaufendes gilt noch; beides „fehlt“ nicht.
MISSING = (status.State.OPEN, status.State.REJECTED)


def missing_pairs(pairs: Sequence[tuple[Person, Department | None]]) -> list[list[str]]:
    """Je Paar (Person, Veranstalter) die Namen der fehlenden oder abgelaufenen Vorlagen des Veranstalters und des
    Vereins (nach Namen). Feste Zahl Abfragen."""
    entries = status.for_persons(list({person.pk: person for person, _ in pairs}.values()), kinds=status.TRAINER_KINDS)
    result = []
    for person, department in pairs:
        wanted = {None, department.pk if department else None}
        result.append(
            sorted(
                entry.template.name
                for entry in entries.get(person.pk, [])
                if entry.state in MISSING and entry.template.department_id in wanted
            )
        )
    return result


def missing(person: Person, department: Department | None) -> list[str]:
    return missing_pairs([(person, department)])[0]


def assign_hint(person: Person, event: Event) -> list[str]:
    return missing(person, event.department)


def assign_hints(pairs: list[tuple[Person, Event]]) -> dict[tuple[int, int], list[str]]:
    found = missing_pairs([(person, event.department) for person, event in pairs])
    return {(person.pk, event.pk): names for (person, event), names in zip(pairs, found, strict=True)}
