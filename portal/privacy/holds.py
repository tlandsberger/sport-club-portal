"""Löschsperren (Spec 5.3): Solange eine Sperre gilt, wird eine Person weder automatisch noch auf Wunsch gelöscht.

Eingebaut ist die Sperre für Abrechnungen: eingereicht ⇒ ohne Ende, freigegeben ⇒ bis einschließlich zum Monatsletzten
des Monats nach der Freigabe (Ortszeit), damit die Kasse den Monat exportieren kann; zurückgegeben sperrt nicht.
Dazu die Sperre für Bestellungen im Shop: jede nicht abgeschlossene, nicht stornierte Bestellung sperrt ohne Ende (auch
bezahlt, aber noch nicht ausgegeben bzw. verschickt). Und die Sperre für SEPA-Mandate: ein laufendes Mandat sperrt ohne
Ende, ein beendetes bis 14 Monate nach seinem Ende (Aufbewahrung nach den SEPA-Regeln). Weitere Sperren melden sich
über ``register_hold`` an (in ``AppConfig.ready``).
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date

from django.utils import timezone

from portal.billing.models import Claim, ClaimStatus
from portal.compliance.retention import add_months
from portal.membership.models import Mandate
from portal.people.models import Person
from portal.shop.models import Order, open_orders_q


@dataclass(frozen=True)
class Hold:
    """Sperre bis einschließlich ``until``; ``None`` heißt ohne Ende. ``text`` folgt auf „Löschung …“."""

    until: date | None
    text: str


HoldSource = Callable[[list[int], date], dict[int, Hold]]
_sources: list[HoldSource] = []


def register_hold(func: HoldSource) -> None:
    """Sperre anmelden: ``func(person_ids, today)`` liefert die Sperren dieser Personen, die heute gelten.
    Doppeltes Anmelden zählt einmal."""
    if func not in _sources:
        _sources.append(func)


def snapshot() -> list[HoldSource]:
    return list(_sources)


def restore(saved: list[HoldSource]) -> None:
    _sources[:] = saved


def _stronger(first: Hold, second: Hold) -> Hold:
    if first.until is None:
        return first
    if second.until is None or second.until > first.until:
        return second
    return first


def holds(person_ids: Iterable[int], today: date) -> dict[int, Hold]:
    """Geltende Sperren je Person (die längste, wenn mehrere gelten); feste Zahl Abfragen je angemeldeter Sperre."""
    ids = list(person_ids)
    result: dict[int, Hold] = {}
    if not ids:
        return result
    for func in list(_sources):
        for person_id, hold in func(ids, today).items():
            result[person_id] = _stronger(result[person_id], hold) if person_id in result else hold
    return result


def hold_of(person: Person, today: date) -> Hold | None:
    return holds([person.pk], today).get(person.pk)


# Abrechnungen

SUBMITTED_TEXT = "wartet auf Freigabe einer Abrechnung"


def _end_of_following_month(day: date) -> date:
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return date(year, month, calendar.monthrange(year, month)[1])


def billing_holds(person_ids: list[int], today: date) -> dict[int, Hold]:
    """Eingereichte Abrechnung sperrt ohne Ende, freigegebene bis zum Ende des Folgemonats der Freigabe."""
    result: dict[int, Hold] = {}
    rows = Claim.objects.filter(
        person_id__in=person_ids, status__in=[ClaimStatus.SUBMITTED, ClaimStatus.APPROVED]
    ).values_list("person_id", "status", "decided_at")
    for person_id, status, decided_at in rows:
        if status == ClaimStatus.SUBMITTED:
            hold = Hold(until=None, text=SUBMITTED_TEXT)
        elif decided_at is not None:
            until = _end_of_following_month(timezone.localdate(decided_at))
            if until < today:
                continue
            hold = Hold(until=until, text=f"wartet bis {until:%d.%m.%Y} (Abrechnung)")
        else:
            continue
        result[person_id] = _stronger(result[person_id], hold) if person_id in result else hold
    return result


# Bestellungen im Shop

OPEN_ORDER_TEXT = "wartet (offene Bestellung)"


def shop_holds(person_ids: list[int], today: date) -> dict[int, Hold]:
    """Nicht abgeschlossene, nicht stornierte Bestellung sperrt ohne Ende (``shop.models.open_orders_q``, wie
    ``shop.services.is_closed``: abgeschlossen ist bezahlt und jeder Liefer-Stand ausgegeben bzw. bei
    Einzelbestellungen verschickt); eine Abfrage."""
    rows = (
        Order.objects.filter(open_orders_q(), person_id__in=person_ids)
        .values_list("person_id", flat=True)
        .order_by()
        .distinct()
    )
    hold = Hold(until=None, text=OPEN_ORDER_TEXT)
    return dict.fromkeys(rows, hold)


# SEPA-Mandate (Mitgliedschaft)

MANDATE_KEEP_MONTHS = 14
RUNNING_MANDATE_TEXT = "wartet (laufendes SEPA-Mandat)"


def mandate_holds(person_ids: list[int], today: date) -> dict[int, Hold]:
    """Laufendes SEPA-Mandat (ohne Ende) sperrt ohne Ende, ein beendetes bis einschließlich 14 Monate nach
    ``ended_on`` (auch ein künftiges Ende mit dem Austritt); eine Abfrage."""
    result: dict[int, Hold] = {}
    for person_id, ended_on in Mandate.objects.filter(person_id__in=person_ids).values_list("person_id", "ended_on"):
        if ended_on is None:
            hold = Hold(until=None, text=RUNNING_MANDATE_TEXT)
        else:
            until = add_months(ended_on, MANDATE_KEEP_MONTHS)
            if until < today:
                continue
            hold = Hold(until=until, text=f"wartet (SEPA-Mandat bis {until:%d.%m.%Y})")
        result[person_id] = _stronger(result[person_id], hold) if person_id in result else hold
    return result
