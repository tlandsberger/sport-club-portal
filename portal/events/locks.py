"""Sperren für Teilnahmen (Spec 6.6): Andere Module (Etappe 3: Abrechnung) melden über ``register_lock``, welche
Teilnahmen gesperrt sind. Gesperrte Teilnahmen lehnen Änderungen an Funktion, Zeit und Stunden ab.

Die Prüfung bekommt eine Teilnahme (auch eine noch nicht gespeicherte für Person und Termin) und liefert den Grund
für die Oberfläche oder ``None``. Optional gibt es dazu eine Prüfung für viele Teilnahmen auf einmal (``batch``,
gleiche Reihenfolge wie die Eingabe), damit Listen eine feste Zahl Abfragen brauchen (``locked_reasons``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Participation

Check = Callable[["Participation"], str | None]
BatchCheck = Callable[[Sequence["Participation"]], list[str | None]]
Registration = tuple[Check, BatchCheck | None]

_checks: list[Registration] = []


def register_lock(check: Check, batch: BatchCheck | None = None) -> None:
    """Prüfung anmelden (in ``AppConfig.ready``), optional mit der Prüfung für viele Teilnahmen; doppeltes Anmelden
    zählt einmal."""
    if all(item != check for item, _ in _checks):
        _checks.append((check, batch))


def locked_reason(participation: Participation) -> str | None:
    """Grund der ersten Sperre, die greift, sonst ``None``."""
    for check, _ in list(_checks):
        reason = check(participation)
        if reason:
            return reason
    return None


def locked_reasons(participations: Sequence[Participation]) -> list[str | None]:
    """``locked_reason`` für viele Teilnahmen, in der Reihenfolge der Eingabe; Prüfungen mit ``batch`` in fester
    Zahl Abfragen. Die Teilnahmen am besten mit Person, Funktion und ``occurrence__event`` laden."""
    rows = list(participations)
    result: list[str | None] = [None] * len(rows)
    for check, batch in list(_checks):
        open_ = [index for index, reason in enumerate(result) if not reason]
        if not open_:
            break
        found = batch([rows[index] for index in open_]) if batch else [check(rows[index]) for index in open_]
        for index, reason in zip(open_, found, strict=True):
            result[index] = reason or None
    return result


def snapshot() -> list[Registration]:
    """Stand der Anmeldungen, für Tests."""
    return list(_checks)


def clear() -> None:
    _checks.clear()


def restore(saved: list[Registration]) -> None:
    _checks.clear()
    _checks.extend(saved)
