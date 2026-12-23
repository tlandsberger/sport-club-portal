"""Punkte „Abrechnung“ (Ich) und „Abrechnungen“ (Abteilung, Verein: prüfen, freigeben, Stundensätze) für das Menü je
Bereich (``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Slot, Viewer
from portal.core.navigation import Item
from portal.events.menu import trainer_person_ids
from portal.people import rights

REVIEW_PAGES = (
    "billing_claims_start",
    "billing_review",
    "billing_claim",
    "billing_claim_return",
    "billing_rates_start",
    "billing_rates",
)


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        if trainer_person_ids(viewer):
            description = "Stunden bestätigen und abrechnen, für dich und vertretene Personen."
            item = Item("Abrechnung", "bi-receipt", "my_claims", description, active=("billing_claim_submit",))
            yield Slot.CLAIMS, item
        return
    # Freigeben dürfen nur Leiter (``billing.rights.can_review``), Administratoren nie.
    if area.scope is not None and rights.person_of(viewer.user) is not None and viewer.offices.leads(area.department):
        yield (
            Slot.BILLING,
            Item(
                "Abrechnungen",
                "bi-clipboard-check",
                "billing_claims",
                "Abrechnungen prüfen und freigeben, Stundensätze pflegen.",
                active=REVIEW_PAGES,
                args=(area.scope,),
            ),
        )
