"""Termin leiten und Teilnehmerliste (Spec 6.2, 6.6).

- **Termin leiten** (Ausnahmen eintragen, andere abmelden): Leitung und Administration des Veranstalters sowie
  Übungsleiter mit Funktion am Termin.
- **Teilnehmerliste** mit Notfallkontakt (bei Gästen Heimatverein, Notfallkontakt und Erziehungsberechtigte aus den
  Gastdaten): Leitung und Administration des Veranstalters (Vereinsleitung auch bei
  deaktivierten Abteilungen), Übungsleiter mit Funktion am Termin ab der Einteilung bis 14 Tage nach dem Termin.
  Niemand bekommt über eine Funktion Rechte an Personen außerhalb dieser Liste.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.db.models import Prefetch
from django.utils import timezone

from portal.people import fields as people_fields
from portal.people import rights
from portal.people.models import DepartmentProfile, FieldDefinition, Person, Representation

from .models import INACTIVE_STATUSES, Event, GuestProfile, Occurrence, Participation, ParticipationStatus
from .targeting import CRITERIA_TYPES

TRAINER_DAYS = 14


def _has_function(user: Any, occurrence: Occurrence) -> bool:
    """Hat die eigene Person des Benutzers eine Funktion am Termin (nicht abgemeldet)?"""
    own = rights.person_of(user)
    if own is None:
        return False
    return (
        Participation.objects.filter(occurrence_id=occurrence.pk, person=own, function__isnull=False)
        .exclude(status__in=INACTIVE_STATUSES)
        .exists()
    )


def _in_trainer_window(occurrence: Occurrence, now: Any = None) -> bool:
    """Übungsleiter dürfen bis 14 Tage nach dem Tag des Termin-Endes (Ortszeit)."""
    last_day = timezone.localtime(occurrence.ends_at).date() + timedelta(days=TRAINER_DAYS)
    return timezone.localtime(now or timezone.now()).date() <= last_day


def can_lead(user: Any, occurrence: Occurrence, now: Any = None) -> bool:
    """Den Termin leiten (Ausnahmen eintragen, andere abmelden): Leitung/Administration des Veranstalters immer,
    Übungsleiter mit Funktion am Termin ab der Einteilung bis 14 Tage nach dem Termin. Bei einer deaktivierten
    Abteilung leitet niemand mehr (die Vereinsleitung sieht nur noch, Spec 6.1)."""
    department = occurrence.event.department
    if department is not None and not department.is_active:
        return False
    if rights.can_manage_events(user, department):
        return True
    return _has_function(user, occurrence) and _in_trainer_window(occurrence, now)


def can_see_participants(user: Any, occurrence: Occurrence, now: Any = None) -> bool:
    """Teilnehmerliste sehen: wie ``can_lead``, dazu die Vereinsleitung bei deaktivierten Abteilungen."""
    department = occurrence.event.department
    if department is not None and not department.is_active and rights.is_club_manager(user):
        return True
    return can_lead(user, occurrence, now)


@dataclass
class Participant:
    """Eine Zeile der Teilnehmerliste; ``contacts`` sind Name und Telefon (sonst E-Mail) der Vertreter. Bei Gästen
    (``guest``) kommen Heimatverein, Notfallkontakt und Erziehungsberechtigte aus den Gastdaten; ``guest_editable``:
    die Daten werden als Gastdaten gepflegt (``guests.editable_ids``)."""

    participation: Participation
    name: str
    birth_year: int | None
    status: str
    function: str
    note: str
    off_target: bool
    exception: bool
    phone: str
    answers: list[tuple[str, str]] = field(default_factory=list)
    fields: list[tuple[str, str]] = field(default_factory=list)
    # Dieselben Werte wie ``fields``, je Feld-ID (für Spalten im Export).
    values: dict[int, str] = field(default_factory=dict)
    contacts: list[tuple[str, str]] = field(default_factory=list)
    guest: bool = False
    guest_editable: bool = False
    home_club: str = ""
    emergency_contact: str = ""
    guardians: str = ""

    @property
    def person(self) -> Person:
        return self.participation.person


def _sort_key(participation: Participation) -> tuple[Any, ...]:
    """Übungsleiter zuerst, dann Angemeldete nach Namen, dann die Warteliste in ihrer Reihenfolge."""
    person = participation.person
    if participation.function is not None:
        return (0, participation.function.position, person.last_name, person.first_name, person.pk)
    if participation.status == ParticipationStatus.REGISTERED:
        return (1, 0, person.last_name, person.first_name, person.pk)
    return (2, 0, participation.registered_at, participation.pk, 0)


def criteria_fields(department_id: int | None) -> list[FieldDefinition]:
    """Kriterien-Felder des Veranstalters, die die Teilnehmerliste zeigt; beim Verein keine."""
    if department_id is None:
        return []
    return list(
        FieldDefinition.objects.filter(
            department_id=department_id, is_active=True, type__in=CRITERIA_TYPES
        ).prefetch_related("options")
    )


def participants(occurrence: Occurrence) -> list[Participant]:
    """Angemeldete und Warteliste mit Angaben, Kriterien-Feldern des Veranstalters und Notfallkontakt; feste Zahl
    Abfragen."""
    return participants_by_occurrence(occurrence.event, [occurrence]).get(occurrence.pk, [])


def participants_by_occurrence(event: Event, occurrences: Sequence[Occurrence]) -> dict[int, list[Participant]]:
    """Wie ``participants`` für mehrere Termine einer Veranstaltung, je Termin-ID; feste Zahl Abfragen, egal wie viele
    Termine."""
    from . import guests, registration

    representatives = Prefetch(
        "person__representatives",
        queryset=Representation.objects.select_related("representative").order_by(
            "representative__last_name", "representative__first_name", "pk"
        ),
    )
    rows = sorted(
        Participation.objects.filter(occurrence_id__in=[occurrence.pk for occurrence in occurrences])
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("person", "function", "occurrence")
        .prefetch_related(representatives),
        key=_sort_key,
    )
    department_id = event.department_id
    criteria = criteria_fields(department_id) if rows else []
    profiles: dict[int, dict[str, Any]] = {}
    if criteria and department_id is not None:
        for person_id, values in DepartmentProfile.objects.filter(
            department_id=department_id, person_id__in=[row.person_id for row in rows]
        ).values_list("person_id", "values"):
            profiles[person_id] = values if isinstance(values, dict) else {}
    sources = registration.answer_sources(rows)
    person_ids = [row.person_id for row in rows]
    guest_profiles = {item.person_id: item for item in GuestProfile.objects.filter(person_id__in=person_ids)}
    editable = guests.editable_ids(guest_profiles) if guest_profiles else set()
    result: dict[int, list[Participant]] = {}
    for row in rows:
        person = row.person
        values = profiles.get(person.pk, {})
        guest = guest_profiles.get(person.pk)
        shown = [
            (definition, people_fields.display_value(definition, values[definition.key]))
            for definition in criteria
            if values.get(definition.key) is not None
        ]
        result.setdefault(row.occurrence_id, []).append(
            Participant(
                participation=row,
                name=person.display_name,
                birth_year=person.birth_date.year if person.birth_date else None,
                status=row.get_status_display(),
                function=row.function.name if row.function else "",
                note=row.note,
                off_target=row.off_target,
                exception=row.exception_by_id is not None,
                phone=person.phone,
                answers=registration.answer_texts(row, sources),
                fields=[(definition.label, text) for definition, text in shown],
                values={definition.pk: text for definition, text in shown},
                contacts=[
                    (link.representative.display_name, link.representative.phone or link.representative.email)
                    for link in person.representatives.all()
                ],
                guest=guest is not None,
                guest_editable=person.pk in editable,
                home_club=guest.home_club if guest else "",
                emergency_contact=guest.emergency_contact if guest else "",
                guardians=guest.guardians if guest else "",
            )
        )
    return result
