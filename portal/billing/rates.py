"""Stundensätze (Spec 5.1): Satz je Person, Funktion und „gültig ab“; es gilt der jüngste bis zum Termintag. Nur für
abrechnungsrelevante Funktionen; die Funktion bestimmt den Veranstalter (``function.department``). Pflege nur durch
Leiter (``rights.can_edit_rate``), jede Änderung mit ``audit.log`` und ``person_id``.

„Funktion nur mit Satz“: ``function_check`` (für viele Paare und Tage ``function_check_batch``) ist bei
``events.trainers.register_function_check`` angemeldet.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.events import visibility
from portal.events.models import Event, EventFunction
from portal.people import rights as people_rights
from portal.people.models import Person

from . import rights
from .models import LOCKING_STATUSES, HourlyRate

MAX_AMOUNT = Decimal("99999.99")
FIELDS = ("function", "valid_from", "amount")


class BillingError(Exception):
    """Die Änderung geht nicht; der Text ist für die Oberfläche."""


# Gültiger Satz


def rate_for(person_id: int, function_id: int, day: date) -> HourlyRate | None:
    """Satz mit dem jüngsten „gültig ab“ bis einschließlich ``day``, sonst ``None``."""
    return (
        HourlyRate.objects.filter(person_id=person_id, function_id=function_id, valid_from__lte=day)
        .order_by("-valid_from")
        .first()
    )


def rates_for(
    person_ids: Iterable[int], function_ids: Iterable[int], until: date
) -> dict[tuple[int, int], list[HourlyRate]]:
    """Sätze bis ``until`` je (Person, Funktion), nach „gültig ab“ absteigend; eine Abfrage. Der gültige Satz für einen
    Tag ist der erste mit ``valid_from <= Tag``."""
    found: dict[tuple[int, int], list[HourlyRate]] = defaultdict(list)
    rows = HourlyRate.objects.filter(
        person_id__in=list(person_ids), function_id__in=list(function_ids), valid_from__lte=until
    ).order_by("person_id", "function_id", "-valid_from")
    for rate in rows:
        found[(rate.person_id, rate.function_id)].append(rate)
    return dict(found)


def rate_in_use(rate: HourlyRate) -> bool:
    """Nutzt eine eingereichte oder freigegebene Abrechnung den Satz? Dann lässt er sich nicht löschen. Zeilen
    zurückgegebener Abrechnungen zählen nicht (Ruling R14): Der Satz lässt sich dann löschen oder ersetzen, die Zeile
    verliert nur den Verweis und behält ihre Werte bis zum erneuten Einreichen."""
    return rate.claim_lines.filter(claim__status__in=LOCKING_STATUSES).exists()


def function_usage(function_ids: list[int]) -> dict[int, int]:
    """Sätze je Funktion (``events.services.register_function_usage``): Funktionen mit Sätzen lassen sich nur
    deaktivieren."""
    rows = HourlyRate.objects.filter(function_id__in=function_ids).values("function_id").annotate(used=Count("pk"))
    return {row["function_id"]: row["used"] for row in rows}


def function_check(person: Person, function: EventFunction, event: Event, day: date) -> str | None:
    """„Funktion nur mit Satz“: abrechnungsrelevante Funktionen nur mit Satz am Termintag."""
    if not function.is_billable or rate_for(person.pk, function.pk, day) is not None:
        return None
    return _missing_text(person, function, day)


def _missing_text(person: Person, function: EventFunction, day: date) -> str:
    return (
        f"Für {person} gibt es am {day:%d.%m.%Y} keinen Stundensatz für „{function}“. "
        "Leiter tragen ihn unter „Stundensätze“ ein."
    )


def function_check_batch(
    pairs: list[tuple[Person, EventFunction]], event: Event, days: list[date]
) -> dict[tuple[int, int, date], str]:
    """``function_check`` für viele Paare (Person, Funktion) und Tage in einer Abfrage
    (``events.trainers.register_function_check``, ``batch``): Gründe nur für die, die nicht gehen."""
    billable = [(person, function) for person, function in pairs if function.is_billable]
    if not billable or not days:
        return {}
    found = rates_for({person.pk for person, _ in billable}, {function.pk for _, function in billable}, max(days))
    reasons: dict[tuple[int, int, date], str] = {}
    for person, function in billable:
        stored = found.get((person.pk, function.pk), [])
        for day in days:
            if not any(rate.valid_from <= day for rate in stored):
                reasons[(person.pk, function.pk, day)] = _missing_text(person, function, day)
    return reasons


# Pflege


def _organizer_text(department: Department | None) -> str:
    return f"Abteilung {department}" if department else "Verein"


def _amount(value: Any) -> Decimal:
    try:
        amount = Decimal(str(value))
    except InvalidOperation, TypeError, ValueError:
        raise BillingError("Bitte gib den Betrag in Euro an.") from None
    if not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT:
        raise BillingError("Der Betrag muss größer als 0 € und höchstens 99.999,99 € sein.")
    if amount != amount.quantize(Decimal("0.01")):
        raise BillingError("Der Betrag hat höchstens zwei Nachkommastellen.")
    return amount.quantize(Decimal("0.01"))


def _is_candidate(person: Person, function: EventFunction) -> bool:
    """Übungsleiter des Veranstalters oder schon mit einem Satz bei ihm."""
    department = function.department
    return (
        people_rights.is_trainer_for(person, department)
        or HourlyRate.objects.filter(person=person, function__department=department).exists()
    )


def _snapshot(rate: HourlyRate) -> dict[str, Any]:
    return {"function": rate.function.name, "valid_from": rate.valid_from, "amount": rate.amount}


def _log(action: str, verb: str, rate: HourlyRate, by: Any, before: dict[str, Any], after: dict[str, Any]) -> None:
    own = " (eigener Satz)" if rights.is_own_rate(by, rate.person) else ""
    text = (
        f"Stundensatz von {rate.person} als {rate.function} ({_organizer_text(rate.function.department)}) "
        f"ab {rate.valid_from:%d.%m.%Y} {verb}{own}"
    )
    changes = audit.diff(before, after, audit.labels_for(HourlyRate, FIELDS))
    audit.log(Area.BILLING, action, text, actor=by, person_id=rate.person_id, changes=changes)


def add_rate(person: Person, function: EventFunction, valid_from: date, amount: Any, by: Any) -> HourlyRate:
    """Neuen Satz anlegen. Nur Leiter des Veranstalters der Funktion (``rights.can_edit_rate``, sonst
    ``PermissionDenied``); nur für abrechnungsrelevante Funktionen und Übungsleiter des Veranstalters (oder Personen
    mit Satz); ein Satz je Tag."""
    department = function.department
    if not rights.can_edit_rate(by, department, person):
        raise PermissionDenied
    if not function.is_billable:
        raise BillingError(f"Sätze gibt es nur für abrechnungsrelevante Funktionen, „{function}“ ist es nicht.")
    value = _amount(amount)
    if not isinstance(valid_from, date):
        raise BillingError("Bitte gib an, ab wann der Satz gilt.")
    if not _is_candidate(person, function):
        raise BillingError(f"{person} ist kein Übungsleiter von {_organizer_text(department)}.")
    exists = f"Für {person} gibt es ab {valid_from:%d.%m.%Y} schon einen Satz für „{function}“. Lösche ihn zuerst."
    if HourlyRate.objects.filter(person=person, function=function, valid_from=valid_from).exists():
        raise BillingError(exists)
    rate = HourlyRate(
        person=person,
        function=function,
        valid_from=valid_from,
        amount=value,
        created_by=by if getattr(by, "pk", None) else None,
    )
    try:
        with transaction.atomic():
            rate.save()
            _log("rate_add", "angelegt", rate, by, {}, _snapshot(rate))
    except IntegrityError:
        raise BillingError(exists) from None
    return rate


def delete_rate(rate: HourlyRate, by: Any) -> None:
    """Satz löschen: gleiche Rechte wie beim Anlegen; nicht, solange eine eingereichte Abrechnung ihn nutzt."""
    if not rights.can_edit_rate(by, rate.function.department, rate.person):
        raise PermissionDenied
    if rate_in_use(rate):
        raise BillingError("Eine eingereichte Abrechnung nutzt diesen Satz. Er lässt sich nicht löschen.")
    with transaction.atomic():
        before = _snapshot(rate)
        _log("rate_delete", "gelöscht", rate, by, before, dict.fromkeys(before))
        rate.delete()


def bound_persons() -> Any:
    """Personen mit Stundensatz (``events.guests.register_binding``): nie automatisch löschen."""
    return HourlyRate.objects.values("person_id")


# Seite „Stundensätze“


@dataclass
class FunctionRates:
    function: EventFunction
    current: HourlyRate | None = None
    future: HourlyRate | None = None
    history: list[HourlyRate] = field(default_factory=list)


@dataclass
class PersonRates:
    person: Person
    functions: list[FunctionRates] = field(default_factory=list)
    can_edit: bool = False
    nobody_can_edit: bool = False


def billable_functions(department: Department | None) -> list[EventFunction]:
    """Funktionen der Seite: abrechnungsrelevante des Veranstalters und solche mit Sätzen, die es nicht mehr sind (zum
    Ansehen und Löschen); nach Reihenfolge. Deaktivierte und nicht mehr abrechnungsrelevante zeigt die Seite nur bei
    Personen mit Satz."""
    with_rates = HourlyRate.objects.filter(function__department=department).values("function_id")
    functions = EventFunction.objects.filter(department=department).filter(Q(is_billable=True) | Q(pk__in=with_rates))
    return list(functions.order_by("position", "name"))


def candidates(department: Department | None) -> list[Person]:
    """Personen der Seite: Übungsleiter des Veranstalters und Personen mit Satz bei ihm."""
    roles = visibility.trainer_roles()
    if department is not None:
        roles = roles.filter(department=department)
    with_rate = HourlyRate.objects.filter(function__department=department).values("person_id")
    persons = Person.objects.filter(pk__in=roles.values("person_id")) | Person.objects.filter(pk__in=with_rate)
    return list(persons.distinct().order_by("last_name", "first_name", "pk"))


def overview(user: Any, department: Department | None, today: date | None = None) -> list[PersonRates]:
    """Je Person und abrechnungsrelevanter Funktion: heute gültiger Satz, nächster künftiger Satz und Verlauf (neueste
    zuerst). Deaktivierte Funktionen erscheinen nur, wenn die Person dort einen Satz hat."""
    today = today or timezone.localdate()
    functions = billable_functions(department)
    persons = candidates(department)
    stored: dict[tuple[int, int], list[HourlyRate]] = defaultdict(list)
    rows = HourlyRate.objects.filter(
        person__in=[person.pk for person in persons], function__in=[function.pk for function in functions]
    ).order_by("-valid_from")
    for rate in rows:
        stored[(rate.person_id, rate.function_id)].append(rate)
    can_edit = rights.rate_editor_check(user, department)
    editors = rights.rate_editor_map(department, persons)
    result = []
    for person in persons:
        entry = PersonRates(person=person, can_edit=can_edit(person))
        entry.nobody_can_edit = not entry.can_edit and not editors[person.pk]
        for function in functions:
            history = stored.get((person.pk, function.pk), [])
            if (not function.is_active or not function.is_billable) and not history:
                continue
            past = [rate for rate in history if rate.valid_from <= today]
            upcoming = [rate for rate in history if rate.valid_from > today]
            entry.functions.append(
                FunctionRates(
                    function=function,
                    current=past[0] if past else None,
                    future=upcoming[-1] if upcoming else None,
                    history=history,
                )
            )
        result.append(entry)
    return result


# Auskunft


def export_person(person: Person) -> list[dict[str, Any]]:
    """Stundensätze der Person für die Auskunft (``events.services.register_export``)."""
    rows = (
        HourlyRate.objects.filter(person=person)
        .select_related("function__department")
        .order_by("valid_from", "function__name", "pk")
    )
    return [
        {
            "Funktion": rate.function.name,
            "Veranstalter": _organizer_text(rate.function.department),
            "Gültig ab": rate.valid_from.isoformat(),
            "Betrag": str(rate.amount),
        }
        for rate in rows
    ]
