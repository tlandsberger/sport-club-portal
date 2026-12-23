"""Punkte „Daten“ (Ich) und „Personen“ (Abteilung, Verein) für das Menü je Bereich (``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Slot, Viewer
from portal.core.navigation import Item

from . import rights

PERSON_PAGES = ("people:detail", "people:edit", "people:field_values")


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        if rights.person_of(viewer.user) is not None:
            yield (
                Slot.DATA,
                Item("Daten", "bi-person-vcard", "people:my_data", "Deine Daten und die deiner vertretenen Personen."),
            )
        return
    description = "Personen, Mitgliedschaften, Rollen und Einladungen."
    if area.department is None:
        if viewer.offices.club_manager:
            active = (*PERSON_PAGES, "people:create", "people:import")
            yield Slot.PEOPLE, Item("Personen", "bi-people", "people:list", description, active=active)
    elif viewer.offices.manages(area.department):
        query = f"abteilung={area.department.pk}"
        yield Slot.PEOPLE, Item("Personen", "bi-people", "people:list", description, active=PERSON_PAGES, query=query)
