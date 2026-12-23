"""Punkte „Abteilungen“ (Verein) und „Einstellungen“ (Abteilung, Verein) für das Menü je Bereich
(``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Slot, Viewer
from portal.core.navigation import Item

CLUB_SETTINGS = ("club_appearance", "club_mail", "club_mail_test", "club_keys", "club_pictograms")
DEPARTMENT_SETTINGS = (
    "people:department_fields",
    "people:field_create",
    "people:field_edit",
    "people:field_options",
)


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        return
    offices = viewer.offices
    if area.department is None:
        # ``people.rights.can_manage_departments`` und ``is_club_manager``
        if offices.club_manager:
            active = ("club_department_create", "club_department_edit", "club_department_branding")
            description = "Abteilungen anlegen und sortieren."
            yield Slot.DEPARTMENTS, Item("Abteilungen", "bi-diagram-3", "club_departments", description, active=active)
            if offices.club_admin:
                description = "Name, Texte, Erscheinungsbild, E-Mail-Versand, Schlüssel und Piktogramme."
            else:  # Vereinsleiter sehen die Angaben und pflegen nur Frist und Freibetrag der Abrechnung.
                description = "Angaben zum Verein, Frist und Freibetrag der Abrechnung."
            item = Item("Einstellungen", "bi-gear", "club_settings", description, active=CLUB_SETTINGS)
            yield Slot.SETTINGS, item
    elif offices.administers(area.department):  # ``people.rights.can_configure_department``
        yield (
            Slot.SETTINGS,
            Item(
                "Einstellungen",
                "bi-gear",
                "club_department_branding",
                "Erscheinungsbild und eigene Felder der Abteilung.",
                active=DEPARTMENT_SETTINGS,
                args=(area.department.pk,),
            ),
        )
