"""„Zu tun“ (Spec 5.5): was jemand tun muss, aus allen Bereichen, für die Startseite und (gefiltert) die Übersicht
eines Bereichs.

Die Fach-Apps melden ihre Aufgaben über ``register`` an (in ``AppConfig.ready``); ``core`` kennt sie nicht. Eine
Quelle bekommt den ``Viewer`` des Benutzers (Ämter und Zwischenspeicher der Anfrage) und liefert ``Todo``-Einträge,
zusammengefasst je Art und Bereich bzw. je Person der Familie und Art, nicht je Datensatz. Rechte prüft jede Quelle
selbst über die Rechte ihrer App; Links in einen Bereich baut sie mit ``areas.area_link``. Jede Quelle kommt mit einer
festen Zahl Abfragen aus, unabhängig von der Zahl der Abteilungen, Personen und Einträge (Test
``test_todo_query_count``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from portal.people import rights

from .areas import Viewer, viewer_areas


@dataclass(frozen=True)
class Todo:
    """Eine Aufgabe: ``text`` (z. B. „3 Abrechnungen freigeben“), ``label`` (Person der Familie, Abteilung oder
    „Verein“; leer, wenn es nichts zu unterscheiden gibt), ``url`` direkt in den Bereich und die Seite und
    ``area_scope``, das Segment des Bereichs (``None`` für „Ich“, ``verein`` oder die ID der Abteilung).
    ``organizer``: Segment des Veranstalters, um den es geht (``verein`` oder die ID der Abteilung; ``None`` in
    „Ich“), für den Filter „Abteilung“ der Vereinsübersicht."""

    text: str
    label: str
    url: str
    area_scope: str | None = None
    organizer: str | None = None


TodoSource = Callable[[Viewer], Iterable[Todo]]
_sources: list[TodoSource] = []


def register(func: TodoSource) -> None:
    """Quelle anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if func not in _sources:
        _sources.append(func)


def collect(user: Any, viewer: Viewer | None = None) -> list[Todo]:
    """Alle Aufgaben des Benutzers aus allen Bereichen, in der Reihenfolge der Bereiche (Ich, Abteilungen, Verein),
    innerhalb eines Bereichs in der Reihenfolge der Quellen. Ohne Person (anonym, inaktiv) keine. ``viewer``: der
    ``Viewer`` der Anfrage (``areas.request_viewer``), damit die Ämter nur einmal geladen werden."""
    if rights.person_of(user) is None:
        return []
    viewer = viewer or Viewer(user)
    found = [todo for source in list(_sources) for todo in source(viewer)]
    order = {area.scope: index for index, area in enumerate(viewer_areas(viewer))}
    return sorted(found, key=lambda todo: order.get(todo.area_scope, len(order)))


def for_area(todos: Iterable[Todo], scope: str | None) -> list[Todo]:
    """Die Aufgaben eines Bereichs (Übersicht von Abteilung bzw. Verein)."""
    return [todo for todo in todos if todo.area_scope == scope]


def personal_label(viewer: Viewer, names: dict[int, str], person_id: int) -> str:
    """Etikett einer Aufgabe in „Ich“: der kurze Name der Person (``people.services.family_names``), wenn jemand
    vertreten wird; sonst „Ich“, wenn der Benutzer weitere Bereiche hat; sonst leer (ohne Amt kein Wort „Ich“,
    Spec 5.1)."""
    if len(names) > 1:
        return names.get(person_id, "")
    return "Ich" if len(viewer_areas(viewer)) > 1 else ""


def count_text(count: int, one: str, many: str) -> str:
    """„Abrechnung freigeben“ bzw. „3 Abrechnungen freigeben“: ``many`` enthält ``{count}``."""
    return one if count == 1 else many.format(count=count)
