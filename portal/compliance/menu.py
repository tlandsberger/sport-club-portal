"""Punkt „Nachweise“: in „Ich“ die eigenen (und die der vertretenen Personen), in Abteilung und Verein Prüfen,
Übersicht und Vorlagen (``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Slot, Viewer
from portal.core.navigation import Item

from . import declarations

MANAGE_PAGES = (
    "compliance_overview_start",
    "compliance_review",
    "compliance_proof_detail",
    "compliance_start",
    "compliance_templates",
    "compliance_template",
    "compliance_template_new",
    "compliance_version",
    "compliance_version_new",
)


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        if declarations.has_records(viewer.user):
            yield (
                Slot.RECORDS,
                Item(
                    "Nachweise",
                    "bi-patch-check",
                    "compliance_my_records",
                    "Erklärungen abgeben und Nachweise einreichen, für dich und vertretene Personen.",
                    active=("compliance_declaration", "compliance_proof"),
                ),
            )
        return
    # ``compliance.rights.can_manage_templates`` für aktive Abteilungen und den Verein
    if area.scope is not None and viewer.offices.manages(area.department):
        yield (
            Slot.COMPLIANCE,
            Item(
                "Nachweise",
                "bi-list-check",
                "compliance_overview",
                "Nachweise prüfen, Stand der Erklärungen, Nachweise und Einwilligungen, Vorlagen.",
                active=MANAGE_PAGES,
                args=(area.scope,),
            ),
        )
