"""Kennzahlen für die Übersicht einer Abteilung bzw. des Vereins (Spec 5.4), z. B. „Termine diese Woche“.

Die Fach-Apps melden sie über ``register_figures`` an (in ``AppConfig.ready``); ``core`` kennt sie nicht. Eine Quelle
bekommt den Bereich und den ``Viewer`` und liefert Kennzahlen nur, wenn der Benutzer im Bereich das Recht auf die
zugehörige Seite hat (dieselbe Regel wie ihr Menüpunkt), mit einer festen Zahl Abfragen."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .areas import Area, Viewer


@dataclass(frozen=True)
class Figure:
    label: str
    value: int
    url: str = ""


FigureSource = Callable[[Area, Viewer], Iterable[Figure]]
_sources: list[FigureSource] = []


def register_figures(func: FigureSource) -> None:
    """Quelle anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if func not in _sources:
        _sources.append(func)


def figures(area: Area, viewer: Viewer) -> list[Figure]:
    """Kennzahlen des Bereichs in der Reihenfolge der Quellen; leer in „Ich“."""
    if area.is_personal:
        return []
    return [figure for source in list(_sources) for figure in source(area, viewer)]
