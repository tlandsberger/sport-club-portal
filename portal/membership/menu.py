"""Punkt „Mitgliedschaft“ in „Ich“ (eigene und vertretene Personen) und im Verein (``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Item, Slot, Viewer

from . import rights

PAGES = (
    "membership_requests",
    "membership_request",
    "membership_resignations",
    "membership_resignation_new",
    "membership_resignation_date",
    "membership_tariffs",
    "membership_tariff_new",
    "membership_tariff_edit",
    "membership_notice_rules",
    "membership_notice_rule_department",
    "membership_sepa",
    "membership_settings",
)
# Seiten zu Tarif und SEPA-Mandat einer Person (von der Personenseite aus) und der Bankverbindung unter „Meine Daten“
# hängen an „Personen“ bzw. „Daten“ und markieren „Mitgliedschaft“ nicht.


PERSONAL_PAGES = ("my_membership_resign", "my_membership_resign_department", "my_membership_apply")


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        if viewer.memo("membership_page", lambda: rights.has_membership_page(viewer.user)):
            yield (
                Slot.MY_MEMBERSHIP,
                Item(
                    "Mitgliedschaft",
                    "bi-person-vcard",
                    "my_membership",
                    "Mitgliedschaften im Verein und in den Abteilungen, Mitgliedschaft beantragen, Austritt erklären.",
                    active=PERSONAL_PAGES,
                ),
            )
        return
    # ``rights.can_view_requests`` (Vereinsleiter oder -administrator)
    if area.kind == "club" and viewer.offices.club_manager:
        yield (
            Slot.MEMBERSHIP,
            Item(
                "Mitgliedschaft",
                "bi-person-vcard",
                "membership_requests",
                "Mitgliedsanträge, Austritte, Tarife, Kündigungsregeln und SEPA.",
                active=PAGES,
            ),
        )
