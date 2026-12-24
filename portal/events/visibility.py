"""Sichtbarkeit der Termine (Spec Abschnitt 5): der einzige Weg zu Terminlisten, Favoriten und Termin-Seiten.

Ein Benutzer sieht einen Termin, wenn für ihn selbst oder eine vertretene Person am Tag des Termins (Ortszeit) gilt:

1. aktives Mitglied der veranstaltenden Abteilung,
2. bei einer Vereinsveranstaltung aktives Vereinsmitglied,
3. eine Teilnahme am Termin (angemeldet oder Warteliste, auch mit Funktion; abgemeldete und unbestätigte zählen
   nicht),
4. Übungsleiter des Veranstalters (Abteilung: Rolle in dieser Abteilung; Verein: Rolle im Verein oder in einer aktiven
   Abteilung).

Dazu sehen Leiter und Administratoren alle Termine ihrer Abteilungen, Vereinsleiter und -administratoren alle.
Termine deaktivierter Abteilungen sehen nur noch Vereinsleiter und -administratoren (Spec 6.1).
"""

from __future__ import annotations

from collections.abc import Container, Iterable
from typing import Any

from django.db.models import Exists, OuterRef, Q, QuerySet
from django.db.models.functions import TruncDate
from django.utils import timezone

from portal.people import rights
from portal.people import services as people_services
from portal.people.models import ClubMembership, DepartmentMembership, Person, Representation, RoleAssignment, RoleKind

from .models import INACTIVE_STATUSES, Event, Occurrence, Participation
from .targeting import MatchContext, in_base_circle


def own_persons(user: Any) -> list[Person]:
    """Die eigene Person des Benutzers (zuerst) und die vertretenen Personen nach Nachname und Vorname
    (``people.services.family_of``)."""
    own = rights.person_of(user)
    if own is None:
        return []
    return people_services.family_of(own)


def _person_ids(own: Person) -> Q:
    """Bedingung „eigene oder vertretene Person“ für ``person_id`` in Unterabfragen."""
    represented = Representation.objects.filter(representative=own).values("represented_id")
    return Q(person_id=own.pk) | Q(person_id__in=represented)


def _with_day(queryset: QuerySet[Occurrence]) -> QuerySet[Occurrence]:
    """Tag des Termins in Ortszeit (``Europe/Berlin``) für die Unterabfragen."""
    return queryset.annotate(day=TruncDate("starts_at", tzinfo=timezone.get_default_timezone()))


def _active_on_day(model: type[ClubMembership] | type[DepartmentMembership], persons: Q, **filters: Any) -> Exists:
    """Aktive Mitgliedschaft am Tag des Termins: Eintritt bis zum Tag, Austritt frühestens am Tag."""
    return Exists(
        model._default_manager.filter(persons, joined_on__lte=OuterRef("day"), **filters).filter(
            Q(left_on__isnull=True) | Q(left_on__gte=OuterRef("day"))
        )
    )


def _participation_q(persons: Q) -> Q:
    """Bedingung 3: Teilnahme am Termin, angemeldet oder auf der Warteliste (abgemeldete und unbestätigte zählen
    nicht)."""
    rows = Participation.objects.filter(persons, occurrence_id=OuterRef("pk")).exclude(status__in=INACTIVE_STATUSES)
    return Q(Exists(rows))


def _member_q(persons: Q) -> Q:
    """Bedingungen 1 und 2: aktives Mitglied des Veranstalters am Tag des Termins."""
    department = _active_on_day(DepartmentMembership, persons, department_id=OuterRef("event__department_id"))
    club = _active_on_day(ClubMembership, persons)
    return Q(department, event__department__isnull=False) | Q(club, event__department__isnull=True)


def _trainer_q(persons: Q) -> Q:
    """Bedingung 4: Übungsleiter des Veranstalters."""
    trainers = RoleAssignment.objects.filter(persons, kind=RoleKind.TRAINER)
    of_department = Exists(trainers.filter(department_id=OuterRef("event__department_id")))
    of_club = Exists(trainers.filter(Q(department__isnull=True) | Q(department__is_active=True)))
    return Q(of_department, event__department__isnull=False) | Q(of_club, event__department__isnull=True)


def _active_organizer() -> Q:
    return Q(event__department__isnull=True) | Q(event__department__is_active=True)


def personal_q(own: Person) -> Q:
    """Termine, die die eigenen Personen selbst betreffen (Mitgliedschaft oder Teilnahme), ohne Übungsleiter und
    Verwaltung; für „Meine Termine“. Braucht ``day`` (``_with_day``)."""
    persons = _person_ids(own)
    return (_member_q(persons) | _participation_q(persons)) & _active_organizer()


def person_q(person_ids: Iterable[int]) -> Q:
    """Bedingungen 1–4 für die Personen selbst (ohne Verwaltung und ohne Vertretung): Sieht eine dieser Personen den
    Termin? Für Favoriten und Benachrichtigungen je Person. Braucht ``day`` (``person_occurrences``)."""
    persons = Q(person_id__in=list(person_ids))
    return (_member_q(persons) | _participation_q(persons) | _trainer_q(persons)) & _active_organizer()


def person_occurrences(person: Person) -> QuerySet[Occurrence]:
    """Termine, die die Person selbst sieht (``person_q``), als eine Abfrage."""
    return _with_day(Occurrence.objects.all()).filter(person_q([person.pk]))


def trainer_roles() -> QuerySet[RoleAssignment]:
    """Rollen Übungsleiter, die zählen: im Verein oder in einer aktiven Abteilung (eine Definition für Sichtbarkeit,
    Tagesplan und Menü)."""
    return RoleAssignment.objects.filter(
        Q(department__isnull=True) | Q(department__is_active=True), kind=RoleKind.TRAINER
    )


def trainer_person_ids(user: Any) -> set[int]:
    """Eigene und vertretene Personen mit Rolle Übungsleiter (``trainer_roles``), in einer Abfrage; für Menü
    („Tagesplan“, „Meine Abrechnung“) und Hilfe."""
    own = rights.person_of(user)
    if own is None:
        return set()
    own_or_represented = Q(person=own) | Q(person__representatives__representative=own)
    return set(trainer_roles().filter(own_or_represented).values_list("person_id", flat=True))


def trainer_scopes(persons: Iterable[Person]) -> dict[int, set[int | None]]:
    """Je Person die Veranstalterbezüge ihrer Rolle Übungsleiter: Abteilungs-IDs (nur aktive) und ``None`` für den
    Verein; eine Abfrage. Für ``person_sees``."""
    scopes: dict[int, set[int | None]] = {}
    roles = (
        trainer_roles().filter(person__in=[person.pk for person in persons]).values_list("person_id", "department_id")
    )
    for person_id, department_id in roles:
        scopes.setdefault(person_id, set()).add(department_id)
    return scopes


def person_sees(
    occurrence: Occurrence,
    person: Person,
    ctx: MatchContext,
    trainers: dict[int, set[int | None]],
    participations: Container[tuple[int, int]],
) -> bool:
    """Wie ``person_q`` für einen Termin, aus vorab geladenen Daten (``MatchContext``, ``trainer_scopes``,
    nicht abgemeldete Teilnahmen je (Person, Termin)); ``occurrence.event.department`` vorab laden."""
    department = occurrence.event.department
    if department is not None and not department.is_active:
        return False
    if in_base_circle(occurrence, person, ctx) or (person.pk, occurrence.pk) in participations:
        return True
    scopes = trainers.get(person.pk, set())
    return bool(scopes) if department is None else department.pk in scopes


def visible_occurrences(user: Any) -> QuerySet[Occurrence]:
    """Alle Termine, die der Benutzer sieht, als eine Abfrage (mit ``day``, dem Tag in Ortszeit)."""
    own = rights.person_of(user)
    if own is None:
        return Occurrence.objects.none()
    occurrences = _with_day(Occurrence.objects.all())
    if rights.is_club_manager(user):
        return occurrences
    persons = _person_ids(own)
    managed = Q(event__department__in=rights.managed_departments(user))
    wanted = _member_q(persons) | _participation_q(persons) | _trainer_q(persons) | managed
    return occurrences.filter(wanted & _active_organizer())


def visible_events(user: Any) -> QuerySet[Event]:
    """Veranstaltungen mit mindestens einem sichtbaren (kommenden oder vergangenen) Termin."""
    return Event.objects.filter(pk__in=visible_occurrences(user).values("event_id"))


def can_view_occurrence(user: Any, occurrence: Occurrence) -> bool:
    return visible_occurrences(user).filter(pk=occurrence.pk).exists()
