"""Demo-Daten anderer Module (``manage.py seed_demo``): ``people`` kennt sie nicht, sie melden sich hier an."""

from __future__ import annotations

from collections.abc import Callable

from portal.club.models import Department

from .models import Person

# Bekommt die Abteilungen nach Namen und die Personen nach Vornamen, in der Transaktion von ``seed_demo``.
Seeder = Callable[[dict[str, Department], dict[str, Person]], None]

_seeders: list[Seeder] = []


def register(seeder: Seeder) -> None:
    """Anmelden in ``AppConfig.ready``; doppeltes Anmelden zählt einmal."""
    if seeder not in _seeders:
        _seeders.append(seeder)


def run(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    for seeder in _seeders:
        seeder(departments, persons)
