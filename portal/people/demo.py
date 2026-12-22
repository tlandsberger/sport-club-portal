"""Demo-Daten anderer Module (``manage.py seed_demo``): ``people`` kennt sie nicht, sie melden sich hier an."""

from __future__ import annotations

from collections.abc import Callable

from portal.club.models import Department

from .models import Person

# Bekommt die Abteilungen nach Namen und die Personen nach Vornamen, in der Transaktion von ``seed_demo``.
Seeder = Callable[[dict[str, Department], dict[str, Person]], None]

_seeders: list[tuple[int, Seeder]] = []


def register(seeder: Seeder, *, phase: int = 0) -> None:
    """Anmelden in ``AppConfig.ready``; doppeltes Anmelden zählt einmal. Die Seeder laufen nach ``phase`` aufsteigend,
    innerhalb einer Phase in Anmeldereihenfolge (z. B. Kataloge vor Stundensätzen vor Veranstaltungen)."""
    if all(item is not seeder for _, item in _seeders):
        _seeders.append((phase, seeder))


def run(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    for _, seeder in sorted(_seeders, key=lambda entry: entry[0]):
        seeder(departments, persons)
