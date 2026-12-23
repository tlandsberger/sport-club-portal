"""Demo-Daten im Datenschutz (``manage.py seed_demo``), angemeldet in ``apps.py``: zwei ausgetretene Personen ohne
Benutzer, die zur Löschung vorgemerkt sind.

- Doris Dorn: ohne Löschsperre, Löschung in gut zwei Monaten.
- Otto Ortmann: ehemaliger Übungsleiter in Turnen mit einer eingereichten Abrechnung (Löschsperre).

Beide sind vor einem Monat ausgetreten und gelten als benachrichtigt. Alles entsteht direkt über die Modelle (Services
nur ohne Benachrichtigungen): Es geht keine Mail raus, und gelöscht wird nichts. Die Abrechnung liegt im Vorvormonat,
damit die Prüfansicht des Vormonats unberührt bleibt.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from django.utils import timezone

from portal.billing import demo as billing_demo
from portal.billing.models import Claim, ClaimLine, ClaimStatus, HourlyRate
from portal.club.models import Department
from portal.compliance.retention import add_months
from portal.core import audit
from portal.core.models import Area
from portal.events import schedules
from portal.events.models import Event, EventFunction, Occurrence, Participation
from portal.people import services as people
from portal.people.models import Person

from . import lifecycle
from .models import DeletionSchedule

# Nach den Abrechnungen (Phase 3) und Erklärungen (Phase 4): Die ausgetretenen Personen bekommen nichts davon.
PHASE = 5

DOMAIN = "musterstadt.example"
JOINED = date(2020, 1, 1)
DEPARTED = ("Doris", "Dorn", date(1971, 4, 2), "w")
HELD = ("Otto", "Ortmann", date(1980, 9, 15), "m")
AMOUNT = Decimal("15.00")


def create(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    today = timezone.localdate()
    left_on = add_months(today, -1)
    turnen = departments["Turnen"]
    departed = _former_member(DEPARTED, turnen)
    if departed is not None:
        _leave_and_schedule(departed, left_on, today)
    held = _former_member(HELD, turnen)
    if held is not None:
        _submitted_claim(held, turnen, persons["Tom"], today)
        _leave_and_schedule(held, left_on, today)


def _former_member(data: tuple[str, str, date, str], department: Department) -> Person | None:
    """Mitglied im Verein und in der Abteilung anlegen; ``None``, wenn es die Person schon gibt."""
    first_name, last_name, birth_date, gender = data
    email = f"{first_name}.{last_name}@{DOMAIN}".lower()
    if Person.objects.filter(email=email).exists():
        return None
    how = "Demo-Daten"
    person = people.create_person(
        {
            "first_name": first_name,
            "last_name": last_name,
            "birth_date": birth_date,
            "gender": gender,
            "email": email,
            "city": "Musterstadt",
        },
        by=None,
        how=how,
    )
    people.join_club(person, JOINED, by=None, how=how)
    people.join_department(person, department, JOINED, by=None, how=how)
    return person


def _leave_and_schedule(person: Person, left_on: date, today: date) -> None:
    """Austritt eintragen und die Vormerkung so anlegen, wie sie der Tagesjob am Austrittstag angelegt hätte, mit
    verschickter Nachricht."""
    people.leave_club(person, left_on, by=None)
    due_on = lifecycle.due_date(left_on, left_on)
    DeletionSchedule.objects.create(
        person=person,
        unbound_since=left_on,
        due_on=due_on,
        notice_sent_at=timezone.make_aware(datetime.combine(left_on, time(12, 0))),
    )
    audit.log(
        Area.PRIVACY,
        "deletion_scheduled",
        f"Löschung vorgemerkt zum {due_on:%d.%m.%Y}",
        actor=None,
        person_id=person.pk,
    )


def _submitted_claim(person: Person, department: Department, head: Person, today: date) -> None:
    """Bestätigter Einsatz beim Kinderturnen im Vorvormonat und die eingereichte Abrechnung dazu."""
    month = billing_demo.month_before(billing_demo.month_before(today.replace(day=1)))
    day = month.replace(day=8)
    starts_at = schedules.local_datetime(day, time(16, 0))
    ends_at = schedules.local_datetime(day, time(17, 0))
    minutes = 60
    event = Event.objects.get(department=department, title="Kinderturnen")
    function = EventFunction.objects.get(department=department, name="Trainer")
    rate = HourlyRate.objects.create(
        person=person,
        function=function,
        valid_from=billing_demo.valid_from(today),
        amount=AMOUNT,
        created_by=head.user,
    )
    occurrence = Occurrence.objects.create(event=event, starts_at=starts_at, ends_at=ends_at)
    participation = Participation.objects.create(
        occurrence=occurrence, person=person, function=function, minutes=minutes, confirmed_at=ends_at
    )
    amount = (AMOUNT * minutes / 60).quantize(Decimal("0.01"))
    claim = Claim.objects.create(
        person=person,
        department=department,
        month=month,
        status=ClaimStatus.SUBMITTED,
        submitted_at=timezone.now(),
        submitted_by_name=person.display_name,
        total_minutes=minutes,
        total_amount=amount,
    )
    ClaimLine.objects.create(
        claim=claim,
        participation=participation,
        rate_ref=rate,
        starts_at=starts_at,
        ends_at=ends_at,
        event_title=event.title,
        function_name=function.name,
        minutes=minutes,
        rate=AMOUNT,
        amount=amount,
    )
    audit.log(Area.BILLING, "claim_submit", f"Demo-Daten: {claim} eingereicht", actor=None, person_id=person.pk)
