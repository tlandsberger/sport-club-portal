"""Bausteine für die Tests der Abrechnung."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from portal.events.models import EventFunction
from portal.events.tests.factories import member, user_of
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


@pytest.fixture(autouse=True)
def _billing_checks():
    """Die Prüfung „Funktion nur mit Satz“ ist angemeldet (Tests anderer Apps setzen die Anmeldungen zurück)."""
    from portal.billing import rates
    from portal.events import trainers

    saved = trainers.snapshot_function_checks()
    trainers.register_function_check(rates.function_check)
    yield
    trainers.restore_function_checks(saved)
