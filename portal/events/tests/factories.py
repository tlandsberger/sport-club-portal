"""Bausteine für Tests von Sichtbarkeit, „Termine“ und Favoriten."""

from __future__ import annotations

from datetime import date, time, timedelta
from itertools import count

from django.utils import timezone

from portal.accounts.tests.factories import make_user
from portal.events import schedules
from portal.events.models import Event, Occurrence, TargetGroup
from portal.people.models import ClubMembership, DepartmentMembership, Person, Representation, RoleAssignment

JOINED = date(2020, 1, 1)
_numbers = count(1)


def today() -> date:
    return timezone.localdate()


def member(*departments, first="Mia", birth=None, left=None, club=True) -> Person:
    """Vereinsmitglied (optional) und Mitglied der Abteilungen."""
    person = Person.objects.create(first_name=first, last_name="Muster", birth_date=birth)
    if club:
        ClubMembership.objects.create(person=person, joined_on=JOINED, left_on=left)
    for department in departments:
        DepartmentMembership.objects.create(person=person, department=department, joined_on=JOINED, left_on=left)
    return person


def user_of(person: Person):
    return make_user(f"person-{next(_numbers)}@example.org", person=person)


def role(person: Person, kind: str, department=None) -> None:
    RoleAssignment.objects.create(person=person, kind=kind, department=department)


def represent(representative: Person, *represented: Person) -> None:
    for person in represented:
        Representation.objects.create(representative=representative, represented=person)


def event_of(department=None, title="Training") -> Event:
    return Event.objects.create(department=department, title=title)


def occurrence(event: Event, days: int = 7, at: time = time(18), day: date | None = None) -> Occurrence:
    day = day or today() + timedelta(days=days)
    starts = schedules.local_datetime(day, at)
    return Occurrence.objects.create(event=event, starts_at=starts, ends_at=starts + timedelta(hours=1))


def group(event: Event, **criteria) -> TargetGroup:
    return TargetGroup.objects.create(event=event, **criteria)


def client_of(user):
    from django.test import Client

    client = Client()
    client.force_login(user)
    return client


def function_of(department=None, name="Trainer"):
    from portal.events.models import EventFunction

    return EventFunction.objects.create(department=department, name=name)


def participation(occurrence_: Occurrence, person: Person, **fields):
    from portal.events.models import Participation

    return Participation.objects.create(occurrence=occurrence_, person=person, **fields)


def trainer(department=None, first="Theo", *, password=True):
    """Benutzer einer Person mit Rolle Übungsleiter beim Veranstalter (Abteilung, sonst Verein); Mitglied der
    Abteilung. Ohne ``password`` hat der Benutzer keinen eingerichteten Anmeldeweg."""
    from portal.people.models import RoleKind

    person = member(*([department] if department else []), first=first)
    role(person, RoleKind.TRAINER, department)
    if password:
        return user_of(person)
    return make_user(f"person-{next(_numbers)}@example.org", person=person, password=None)
