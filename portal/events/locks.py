"""Sperren für Teilnahmen (Spec 6.6): Andere Module (Etappe 3: Abrechnung) melden über ``register_lock``, welche
Teilnahmen gesperrt sind. Gesperrte Teilnahmen lehnen Änderungen an Funktion, Zeit und Stunden ab.

Die Prüfung bekommt eine Teilnahme (auch eine noch nicht gespeicherte für Person und Termin) und liefert den Grund
für die Oberfläche oder ``None``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Participation

Check = Callable[["Participation"], str | None]

_checks: list[Check] = []


def register_lock(check: Check) -> None:
    """Prüfung anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if check not in _checks:
        _checks.append(check)


def locked_reason(participation: Participation) -> str | None:
    """Grund der ersten Sperre, die greift, sonst ``None``."""
    for check in list(_checks):
        reason = check(participation)
        if reason:
            return reason
    return None


def snapshot() -> list[Check]:
    """Stand der Anmeldungen, für Tests."""
    return list(_checks)


def clear() -> None:
    _checks.clear()


def restore(saved: list[Check]) -> None:
    _checks.clear()
    _checks.extend(saved)
