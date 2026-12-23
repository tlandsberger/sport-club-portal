"""Kennzahlen für die Übersicht einer Abteilung bzw. des Vereins (Spec 5.4), z. B. „Termine diese Woche“.

Die Fach-Apps melden sie über ``register_figures`` an (in ``AppConfig.ready``); ``core`` kennt sie nicht. Eine Quelle
bekommt den Bereich, den ``Viewer`` und im Verein den Filter „Abteilung“ (``areas.DepartmentFilter``, sonst ``None``)
und liefert Kennzahlen nur, wenn der Benutzer im Bereich das Recht auf die zugehörige Seite hat (dieselbe Regel wie ihr
Menüpunkt), mit einer festen Zahl Abfragen. Mit gewähltem Filter zählt sie nur die gezeigten Veranstalter
(``DepartmentFilter.shown``) und hängt den Filter an ihren Link (``filter_query``)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from django.db.models import Q

from portal.club.models import Department

from .areas import CLUB_SCOPE, FILTER_PARAM, Area, DepartmentFilter, Viewer, with_query
from .todo import Todo


@dataclass(frozen=True)
class Figure:
    label: str
    value: int
    url: str = ""


FigureSource = Callable[[Area, Viewer, DepartmentFilter | None], Iterable[Figure]]
_sources: list[FigureSource] = []


def register_figures(func: FigureSource) -> None:
    """Quelle anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if func not in _sources:
        _sources.append(func)


def figures(area: Area, viewer: Viewer, department_filter: DepartmentFilter | None = None) -> list[Figure]:
    """Kennzahlen des Bereichs in der Reihenfolge der Quellen; leer in „Ich“. ``department_filter``: der Filter
    „Abteilung“ der Vereinsübersicht."""
    if area.is_personal:
        return []
    return [figure for source in list(_sources) for figure in source(area, viewer, department_filter)]


def selected(department_filter: DepartmentFilter | None) -> DepartmentFilter | None:
    """Der Filter, wenn er eingrenzt (nicht „Alle“); sonst ``None``."""
    return department_filter if department_filter is not None and department_filter.selected else None


def filter_query(url: str, department_filter: DepartmentFilter | None) -> str:
    """``url`` mit dem gewählten Filter „Abteilung“ (unverändert ohne Eingrenzung)."""
    chosen = selected(department_filter)
    return with_query(url, f"{FILTER_PARAM}={chosen.selected}") if chosen is not None else url


def organizers_q(field: str, department_filter: DepartmentFilter | None) -> Q | None:
    """Bedingung „Veranstalter unter den gezeigten“ für das Feld ``field`` (z. B. ``event__department``); ``None``
    ohne Eingrenzung."""
    chosen = selected(department_filter)
    if chosen is None:
        return None
    ids = [item.pk for item in chosen.shown if item is not None]
    condition = Q(**{f"{field}__in": ids})
    if None in chosen.shown:
        condition |= Q(**{f"{field}__isnull": True})
    return condition


def club_organizers(todos: Iterable[Todo]) -> list[Department | None]:
    """Auswahl des Filters „Abteilung“ der Vereinsübersicht: der Verein, die aktiven Abteilungen und deaktivierte, zu
    denen es noch Aufgaben gibt (z. B. offene Abrechnungen aus der Zeit davor)."""
    extra = {int(todo.organizer) for todo in todos if todo.organizer and todo.organizer.isdigit()}
    departments = Department.objects.filter(Q(is_active=True) | Q(pk__in=extra)).order_by("position", "name")
    return [None, *departments]


def filter_todos(todos: Iterable[Todo], department_filter: DepartmentFilter | None) -> list[Todo]:
    """Aufgaben der gezeigten Veranstalter (alle ohne Eingrenzung)."""
    chosen = selected(department_filter)
    if chosen is None:
        return list(todos)
    keys = {CLUB_SCOPE if item is None else str(item.pk) for item in chosen.shown}
    return [todo for todo in todos if todo.organizer in keys]
