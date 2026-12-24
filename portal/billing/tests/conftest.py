"""Bausteine für die Tests der Abrechnung."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from portal.events import schedules
from portal.events.models import EventFunction, Occurrence, Participation
from portal.events.tests.factories import member, today, user_of
from portal.people.models import RoleAssignment, RoleKind


def billable(department, name="Trainer") -> EventFunction:
    return EventFunction.objects.create(department=department, name=name, is_billable=True)


def head_of(department, *, self_approval=False, first="Lars"):
    """Benutzer eines Abteilungsleiters, optional mit „Darf eigene Abrechnungen freigeben“."""
    person = member(department, first=first)
    RoleAssignment.objects.create(
        person=person, kind=RoleKind.DEPARTMENT_HEAD, department=department, allows_self_approval=self_approval
    )
    return user_of(person)


def make_trainer(person, department) -> None:
    RoleAssignment.objects.create(person=person, kind=RoleKind.TRAINER, department=department)


def add(person, function, valid_from=date(2026, 1, 1), amount="15.00", by=None):
    from portal.billing import rates

    return rates.add_rate(person, function, valid_from, Decimal(amount), by)


def rate_of(person, function, valid_from: date, amount: str = "15.00"):
    """Satz ohne Rechteprüfung (für Tests, die nur einen vorhandenen Satz brauchen)."""
    from portal.billing.models import HourlyRate

    return HourlyRate.objects.create(person=person, function=function, valid_from=valid_from, amount=Decimal(amount))


def last_month() -> date:
    """Erster des Vormonats: abgeschlossen, also einreichbar."""
    return (today().replace(day=1) - timedelta(days=1)).replace(day=1)


def held(event, day: date, at: time = time(18), minutes: int = 60) -> Occurrence:
    """Termin am Tag (Ortszeit)."""
    starts: datetime = schedules.local_datetime(day, at)
    return Occurrence.objects.create(event=event, starts_at=starts, ends_at=starts + timedelta(minutes=minutes))


def worked(occurrence, person, function, minutes: int | None = 60, **fields) -> Participation:
    """Einsatz mit Funktion; mit ``minutes`` bestätigt, mit ``None`` unbestätigt."""
    confirmed = occurrence.starts_at if minutes is not None else None
    return Participation.objects.create(
        occurrence=occurrence, person=person, function=function, minutes=minutes, confirmed_at=confirmed, **fields
    )


@pytest.fixture(autouse=True)
def _billing_checks():
    """Prüfung „Funktion nur mit Satz“ und Sperre sind angemeldet (Tests anderer Apps setzen die Anmeldungen
    zurück)."""
    from portal.billing import rates, services
    from portal.events import locks, trainers

    saved = trainers.snapshot_function_checks()
    saved_locks = locks.snapshot()
    trainers.register_function_check(rates.function_check, rates.function_check_batch)
    locks.register_lock(services.lock_reason, services.lock_reasons)
    yield
    trainers.restore_function_checks(saved)
    locks.restore(saved_locks)
