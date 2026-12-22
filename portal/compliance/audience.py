"""Wer gefragt wird (Spec 5.2) und bis wann jemand Übungsleiter war (Spec 5.7).

Einwilligungen fragen zusätzlich Vereinsmitglieder (aktive Vereinsmitgliedschaft, nur bei Vereinsvorlagen),
Abteilungsmitglieder (aktiver Zeitraum in der Abteilung; beim Verein in irgendeiner) und Gäste (Rolle Gast beim
Veranstalter; beim Verein bei irgendeinem). Alle Zielgruppen löst ``groups`` gebündelt auf.

Übungsleiter eines Veranstalters ist, wer dort die Rolle Übungsleiter hat (``visibility.trainer_roles``), an einem
nicht abgesagten Termin der letzten 12 Monate eine Funktion hatte oder in einem laufenden Zeitplan fest eingeteilt
ist. Deaktivierte Abteilungen zählen nirgends. Beim Verein (``department=None``) zählt jeder Veranstalter. Rollen
werden beim Entziehen gelöscht, darum hält ein täglicher Job je Person „zuletzt Übungsleiter am“ fest.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department
from portal.events import visibility
from portal.events.models import Participation, ParticipationStatus, ScheduleTrainer
from portal.people import services as people
from portal.people.models import DepartmentMembership, RoleAssignment, RoleKind

from .models import Audience, Template, TrainerActivity


def _year_before(day: date) -> date:
    """Gleicher Kalendertag ein Jahr früher; aus dem 29.02. wird der 28.02."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def _midnight(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_default_timezone())


def _active_department(path: str) -> Q:
    """Veranstalter ist der Verein oder eine aktive Abteilung (wie bei ``visibility.trainer_roles``)."""
    return Q(**{f"{path}__isnull": True}) | Q(**{f"{path}__is_active": True})


def organizers_of(today: date, person_ids: Collection[int] | None = None) -> dict[int, set[int | None]]:
    """Je Übungsleiter die Veranstalter, bei denen er es ist (Abteilungs-ID, ``None`` = Verein); ohne ``person_ids``
    für alle Personen. Immer drei Abfragen."""
    roles = visibility.trainer_roles()
    functions = Participation.objects.filter(
        _active_department("occurrence__event__department"),
        function__isnull=False,
        status=ParticipationStatus.REGISTERED,
        occurrence__cancelled_at__isnull=True,
        occurrence__starts_at__gte=_midnight(_year_before(today)),
        occurrence__starts_at__lt=_midnight(today + timedelta(days=1)),
    ).filter(occurrence__starts_at__lte=timezone.now())
    fixed = ScheduleTrainer.objects.filter(
        Q(schedule__valid_until__isnull=True) | Q(schedule__valid_until__gte=today),
        _active_department("schedule__event__department"),
        schedule__valid_from__lte=today,
    )
    if person_ids is not None:
        roles = roles.filter(person_id__in=person_ids)
        functions = functions.filter(person_id__in=person_ids)
        fixed = fixed.filter(person_id__in=person_ids)
    found: dict[int, set[int | None]] = {}
    for rows in (
        roles.values_list("person_id", "department_id"),
        functions.values_list("person_id", "occurrence__event__department_id"),
        fixed.values_list("person_id", "schedule__event__department_id"),
    ):
        for person_id, department_id in rows.order_by().distinct():
            found.setdefault(person_id, set()).add(department_id)
    return found


def is_among(organizers: set[int | None], department_id: int | None) -> bool:
    """Zählt einer der Veranstalter für diesen? Beim Verein jeder."""
    return bool(organizers) if department_id is None else department_id in organizers


def trainer_ids(department: Department | None, today: date) -> set[int]:
    """Übungsleiter des Veranstalters; ``None`` (Verein) = bei irgendeinem. Feste Zahl Abfragen."""
    wanted = department.pk if department else None
    return {person_id for person_id, found in organizers_of(today).items() if is_among(found, wanted)}


# Alle Zielgruppen


@dataclass(frozen=True)
class Groups:
    """Geladene Zielgruppen: je Person die Veranstalter, bei denen sie Übungsleiter bzw. Gast ist, die aktiven
    Abteilungen ihrer Mitgliedschaft und ob sie aktives Vereinsmitglied ist. Nicht geladene Gruppen bleiben leer."""

    trainers: dict[int, set[int | None]] = field(default_factory=dict)
    club: frozenset[int] = frozenset()
    members: dict[int, set[int | None]] = field(default_factory=dict)
    guests: dict[int, set[int | None]] = field(default_factory=dict)

    def person_ids(self) -> set[int]:
        return {*self.trainers, *self.club, *self.members, *self.guests}

    def includes(self, template: Template, person_id: int) -> bool:
        """Richtet sich die Vorlage an die Person?"""
        department = template.department_id
        chosen = template.audience
        return (
            (Audience.TRAINERS in chosen and is_among(self.trainers.get(person_id, set()), department))
            or (Audience.CLUB_MEMBERS in chosen and department is None and person_id in self.club)
            or (Audience.DEPARTMENT_MEMBERS in chosen and is_among(self.members.get(person_id, set()), department))
            or (Audience.GUESTS in chosen and is_among(self.guests.get(person_id, set()), department))
        )

    def departments_of(self, person_id: int) -> set[int]:
        """Abteilungen, zu denen die Person als Übungsleiter, Mitglied oder Gast gehört (ohne Verein)."""
        found = self.trainers.get(person_id, set()) | self.members.get(person_id, set())
        return {pk for pk in found | self.guests.get(person_id, set()) if pk is not None}


def _by_person(rows: Iterable[tuple[int, int | None]]) -> dict[int, set[int | None]]:
    found: dict[int, set[int | None]] = {}
    for person_id, department_id in rows:
        found.setdefault(person_id, set()).add(department_id)
    return found


def groups(audiences: Collection[str], today: date, person_ids: Collection[int] | None = None) -> Groups:
    """Die gewählten Zielgruppen laden (ohne ``person_ids`` für alle Personen); höchstens sechs Abfragen. Deaktivierte
    Abteilungen zählen nicht."""

    def only(rows: Any, path: str = "person_id") -> Any:
        return rows if person_ids is None else rows.filter(**{f"{path}__in": person_ids})

    trainers = organizers_of(today, person_ids) if Audience.TRAINERS in audiences else {}
    club: frozenset[int] = frozenset()
    if Audience.CLUB_MEMBERS in audiences:
        club = frozenset(only(people.active_members(clubwide=True, on=today)).values_list("person_id", flat=True))
    members: dict[int, set[int | None]] = {}
    if Audience.DEPARTMENT_MEMBERS in audiences:
        active = DepartmentMembership.objects.filter(joined_on__lte=today, department__is_active=True).filter(
            Q(left_on__isnull=True) | Q(left_on__gte=today)
        )
        members = _by_person(only(active).values_list("person_id", "department_id").order_by().distinct())
    guests: dict[int, set[int | None]] = {}
    if Audience.GUESTS in audiences:
        roles = RoleAssignment.objects.filter(_active_department("department"), kind=RoleKind.GUEST)
        guests = _by_person(only(roles).values_list("person_id", "department_id").order_by().distinct())
    return Groups(trainers, club, members, guests)


def persons_for_consent(template: Template, today: date) -> set[int]:
    """Personen, an die sich die Vorlage richtet (alle Zielgruppen); feste Zahl Abfragen."""
    found = groups(template.audience, today)
    return {person_id for person_id in found.person_ids() if found.includes(template, person_id)}


# Ende der Tätigkeit


def record_activity(today: date | None = None) -> None:
    """Tagesjob: „zuletzt Übungsleiter am“ für alle, die es gerade (bei irgendeinem Veranstalter) sind."""
    today = today or timezone.localdate()
    TrainerActivity.objects.bulk_create(
        [TrainerActivity(person_id=person_id, last_active_on=today) for person_id in trainer_ids(None, today)],
        update_conflicts=True,
        unique_fields=["person"],
        update_fields=["last_active_on"],
    )


def export_person(person: Any) -> dict[str, Any]:
    """Teil „Erklärungen, Nachweise und Einwilligungen“ der Auskunft (``events.services.register_export``)."""
    last = TrainerActivity.objects.filter(person=person).values_list("last_active_on", flat=True).first()
    return {"Zuletzt Übungsleiter am": last.isoformat() if last else None}
