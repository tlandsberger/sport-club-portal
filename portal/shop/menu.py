"""Punkt „Shop“: in „Ich“ Produkte und Bestellungen (für dich und vertretene Personen), in Abteilung und Verein die
Verwaltung des Shops (``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Item, Slot, Viewer

from . import catalog

MANAGE_PAGES = (
    "shop_manage",
    "shop_product_new",
    "shop_product_edit",
    "shop_rounds",
    "shop_round_new",
    "shop_round_edit",
    "shop_single_orders",
    "shop_settings",
    "shop_round",
    "shop_order_manage",
    "shop_order_create",
)
PERSONAL_PAGES = ("my_shop", "shop_round_order", "shop_single_order")
ORDER_PAGES = ("my_orders", "my_order")


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        products, orders = viewer.memo("shop", lambda: catalog.shop_state(viewer.user))
        if products or orders:
            description = "Produkte bestellen, für dich und vertretene Personen."
            yield Slot.MY_SHOP, Item("Shop", "bi-bag", "my_shop", description, active=PERSONAL_PAGES)
        if orders:
            description = "Stand, Betrag und Zahlungsinformationen deiner Bestellungen."
            yield (
                Slot.MY_ORDERS,
                Item("Meine Bestellungen", "bi-box-seam", "my_orders", description, active=ORDER_PAGES),
            )
        return
    # ``rights.can_manage_shop`` (wie ``people.rights.can_manage_events``)
    if area.scope is not None and viewer.offices.manages(area.department):
        yield (
            Slot.SHOP,
            Item(
                "Shop",
                "bi-bag",
                "shop_manage",
                "Produkte, Bestellrunden und Einzelbestellungen.",
                active=MANAGE_PAGES,
                args=(area.scope,),
            ),
        )
