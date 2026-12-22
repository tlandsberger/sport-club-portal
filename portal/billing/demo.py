"""Demo-Daten der Abrechnung (``manage.py seed_demo``), angemeldet in ``apps.py`` zwischen den Katalogen und den
Veranstaltungen von ``portal.events`` (Phase 1): Stundensätze für die Demo-Übungsleiter, damit sie ihre
abrechnungsrelevanten Funktionen übernehmen dürfen.

„Gültig ab“ liegt vor dem frühesten Demo-Termin (vergangene Termine bis 10 Tage vor heute, ``events/demo.py``).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from portal.club.models import Department
from portal.events.models import EventFunction
from portal.people.models import Person, RoleAssignment, RoleKind

from . import rates

PHASE = 1
# Funktion → Betrag je Stunde; andere abrechnungsrelevante Funktionen bekommen den letzten Betrag
AMOUNTS = {"Trainer": Decimal("15.00"), "Co-Trainer": Decimal("10.00")}
DEFAULT_AMOUNT = Decimal("10.00")


def valid_from(today: date) -> date:
    """Erster Tag des vorletzten Monats: sicher vor allen Demo-Terminen."""
    previous = today.replace(day=1) - timedelta(days=1)
    return (previous.replace(day=1) - timedelta(days=1)).replace(day=1)


def create(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    head = RoleAssignment.objects.filter(kind=RoleKind.CLUB_HEAD, person__in=persons.values()).first()
    if head is None:
        return
    by = head.person.user
    start = valid_from(timezone.localdate())
    roles = RoleAssignment.objects.filter(kind=RoleKind.TRAINER, person__in=persons.values()).order_by("pk")
    for role in roles.select_related("person", "department"):
        functions = EventFunction.objects.filter(department=role.department, is_billable=True).order_by("position")
        for function in functions:
            amount = AMOUNTS.get(function.name, DEFAULT_AMOUNT)
            rates.add_rate(role.person, function, start, amount, by)
