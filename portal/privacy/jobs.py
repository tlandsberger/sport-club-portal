"""Ein gemeinsamer Tagesjob für den Datenschutz in fester Reihenfolge (Ruling P1): Volljährigkeit, dann Vormerken,
dann Löschen. Spätere Schritte kommen hier dazu."""

from __future__ import annotations

from . import deletion, lifecycle


def daily() -> None:
    lifecycle.refresh()
    deletion.run()
