"""Demo-Daten der Abrechnung (``manage.py seed_demo``), angemeldet in ``apps.py``.

- Phase 1 (``create``, vor den Veranstaltungen): Stundensätze für die Demo-Übungsleiter, damit sie ihre
  abrechnungsrelevanten Funktionen übernehmen dürfen.
- Phase 3 (``create_claims``, nach den Veranstaltungen): Frist und Freibetrag am Verein, vergangene Einsätze und
  Abrechnungen. Ulf (Leichtathletik) hat eine freigegebene und eine eingereichte Abrechnung, dazu den offenen Monat aus
  ``events/demo.py``; Paula (Turnen) hat einen abgelaufenen Monat mit einem noch offenen Einsatz zum Einreichen.

Freigegeben ist immer der Vorvormonat, eingereicht der Vormonat: Beide sind an jedem Tag abgelaufen, haben keine
unbestätigten Einsätze und sind innerhalb der Frist (``events/demo.py`` hält seine vergangenen Termine im laufenden
Monat). Vereinsfunktionen bekommen keinen Satz, weil keine Demo-Vereinsveranstaltung abrechnungsrelevant besetzt ist.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal

from django.utils import timezone

from portal.accounts.models import User
from portal.club.models import Club, Department
from portal.events import schedules, trainers
from portal.events import services as event_services
from portal.events.models import Event, EventFunction
from portal.people.models import Person, RoleAssignment, RoleKind

from . import rates, services

PHASE = 1
CLAIMS_PHASE = 3
DEADLINE_DAY, DEADLINE_MONTHS = 5, 3
ALLOWANCE = Decimal("3000.00")
# Funktion → Betrag je Stunde; andere abrechnungsrelevante Funktionen bekommen den letzten Betrag
AMOUNTS = {"Trainer": Decimal("15.00"), "Co-Trainer": Decimal("10.00")}
DEFAULT_AMOUNT = Decimal("10.00")


def month_before(month: date) -> date:
    return (month - timedelta(days=1)).replace(day=1)


def valid_from(today: date) -> date:
    """Erster Tag des Vorvormonats: vor allen Demo-Terminen."""
    return month_before(month_before(today.replace(day=1)))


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


def create_claims(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    athletics, turnen = departments["Leichtathletik"], departments["Turnen"]
    ulf, paula, head = persons["Ulf"], persons["Paula"], persons["Lena"].user
    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = DEADLINE_DAY, DEADLINE_MONTHS
    club.tax_free_allowance = ALLOWANCE
    club.save(update_fields=["billing_deadline_day", "billing_deadline_months", "tax_free_allowance"])

    previous = month_before(timezone.localdate().replace(day=1))
    earlier = month_before(previous)
    for month in (earlier, previous):
        for day in (8, 15):
            _duty(athletics, "Lauftraining", ulf, month.replace(day=day), (time(18, 0), time(19, 30)), head)
    approved = services.submit(ulf, athletics, earlier, ulf.user)
    services.approve(approved, head)
    services.submit(ulf, athletics, previous, ulf.user)

    # Ein abgelaufener Monat zum Einreichen: ein Einsatz bestätigt, einer noch offen.
    for day, confirm in ((9, True), (16, False)):
        hours = (time(16, 0), time(17, 0))
        _duty(turnen, "Kinderturnen", paula, previous.replace(day=day), hours, persons["Tom"].user, confirm=confirm)


def _duty(
    department: Department,
    title: str,
    person: Person,
    day: date,
    hours: tuple[time, time],
    by: User,
    *,
    confirm: bool = True,
) -> None:
    """Vergangener Termin der Veranstaltung mit der Person als Trainer."""
    start, end = hours
    occurrence = event_services.add_occurrence(
        Event.objects.get(department=department, title=title),
        {"starts_at": schedules.local_datetime(day, start), "ends_at": schedules.local_datetime(day, end)},
        by,
    )
    function = EventFunction.objects.get(department=department, name="Trainer")
    participation = trainers.set_function(occurrence, person, function, by)
    if confirm:
        trainers.confirm(participation, trainers.default_minutes(occurrence), person.user)
