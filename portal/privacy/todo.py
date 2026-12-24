"""Datenschutz in „Zu tun“ (``portal.core.todo``, Spec 5.5) und in der Übersicht des Vereins (``portal.core.overview``):
vorgemerkte Löschungen, deren Nachricht nicht zugestellt ist oder die eine Sperre aufhält. Was die Löschung aufhält,
sehen nur Vereinsleiter und Vereinsadministratoren (wie ``display.notes``)."""

from __future__ import annotations

from collections.abc import Iterator

from django.urls import reverse

from portal.core.areas import CLUB_LABEL, CLUB_SCOPE, Area, DepartmentFilter, Viewer
from portal.core.overview import Figure
from portal.core.todo import Todo, count_text

from . import display


def _list_url() -> str:
    """Personenliste des Vereins mit dem Filter „Löschung vorgemerkt“."""
    return f"{reverse('people:list', args=[CLUB_SCOPE])}?{display.FILTER_KEY}=1"


def _attention(viewer: Viewer) -> tuple[int, int, int]:
    found: tuple[int, int, int] = viewer.memo("privacy_attention", display.attention)
    return found


def deletions(viewer: Viewer) -> Iterator[Todo]:
    if not viewer.offices.club_manager:
        return
    _, undelivered, waiting = _attention(viewer)
    if undelivered:
        text = count_text(
            undelivered,
            "Nachricht zur Löschung nicht zugestellt",
            "{count} Nachrichten zur Löschung nicht zugestellt",
        )
        yield Todo(text, CLUB_LABEL, _list_url(), CLUB_SCOPE, CLUB_SCOPE)
    if waiting:
        text = count_text(waiting, "Löschung durch Sperre aufgehalten", "{count} Löschungen durch Sperre aufgehalten")
        yield Todo(text, CLUB_LABEL, _list_url(), CLUB_SCOPE, CLUB_SCOPE)


def figures(area: Area, viewer: Viewer, department_filter: DepartmentFilter | None = None) -> Iterator[Figure]:
    """„Löschung vorgemerkt“ in der Übersicht des Vereins (Vereinsleiter und -administratoren); mit Filter auf eine
    Abteilung nicht (die Löschung gehört zum Verein)."""
    if area.kind != "club" or not viewer.offices.club_manager:
        return
    if department_filter is not None and department_filter.selected not in ("", CLUB_SCOPE):
        return
    total, _, _ = _attention(viewer)
    yield Figure(display.FILTER_LABEL, total, _list_url())
