"""Excel-Export einer Bestellrunde und der offenen Einzelbestellungen. Rechte prüft der Aufrufer
(``rights.can_manage_orders``); jeder Export wird protokolliert (``log_round_export``, ``log_single_export``)."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any

from django.utils import timezone
from django.utils.text import slugify
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.core.xlsx import CONTENT_TYPE, save, write

from . import catalog, services
from .models import Order, OrderRound

__all__ = [
    "CONTENT_TYPE",
    "log_round_export",
    "log_single_export",
    "round_filename",
    "round_xlsx",
    "single_filename",
    "single_orders_xlsx",
]

ORDERS_SHEET = "Bestellungen"


def _date(value: datetime | None) -> str:
    return f"{timezone.localtime(value):%d.%m.%Y}" if value else ""


def _orders(**filters: Any) -> list[Order]:
    rows = Order.objects.filter(**filters).select_related("person").prefetch_related("lines", "shipments")
    return list(rows.order_by("person__last_name", "person__first_name", "number"))


def _positions(order: Order) -> str:
    return "\n".join(
        f"{line.quantity} × {line}" + (f" („{line.note}“)" if line.note else "") for line in order.lines.all()
    )


def _ticks(order: Order, field: str) -> str:
    """Je Partner-Shop eine Zeile; bei nur einem Partner-Shop nur das Datum."""
    shipments = list(order.shipments.all())
    if len(shipments) == 1:
        return _date(getattr(shipments[0], field))
    return "\n".join(
        f"{shipment.partner}: {_date(getattr(shipment, field))}" for shipment in shipments if getattr(shipment, field)
    )


AMOUNT_HEADS = ["Vorläufiger Betrag", "Bestätigter Betrag", "Betrag bestätigt", "bezahlt"]


def _amounts(order: Order) -> list[Any]:
    return [order.estimated_total, order.confirmed_total, _date(order.confirmed_at), _date(order.paid_at)]


def _sheet_title(name: str, used: set[str]) -> str:
    """Excel: höchstens 31 Zeichen, ohne ``[]:*?/\\``, je Mappe eindeutig (ohne Groß-/Kleinschreibung)."""
    cleaned = " ".join(re.sub(r"[\[\]:*?/\\]", " ", name).split())
    # Erst kürzen, dann Ränder säubern: Excel erlaubt kein Apostroph am Anfang oder Ende.
    base = cleaned[:31].strip("' ") or "Partner-Shop"
    title, number = base, 1
    while title.casefold() in used:
        number += 1
        title = f"{base[: 31 - len(str(number)) - 1].rstrip(chr(39) + ' ')} {number}"
    used.add(title.casefold())
    return title


def round_xlsx(round: OrderRound) -> bytes:
    """Ein Blatt je Partner-Shop (ohne stornierte Bestellungen) und das Blatt „Bestellungen“."""
    orders = _orders(round=round)
    items: dict[str, Counter[tuple[str, str, str]]] = {}
    for order in orders:
        if order.cancelled_at:
            continue
        for line in order.lines.all():
            key = (line.product_name, line.variant_name, line.note)
            items.setdefault(line.partner, Counter())[key] += line.quantity

    book = Workbook()
    book.remove(book.active)
    used = {ORDERS_SHEET.casefold()}
    for partner in sorted(items):
        totals: Counter[tuple[str, str]] = Counter()
        for (product, variant, _), quantity in items[partner].items():
            totals[product, variant] += quantity
        rows: list[list[Any]] = [["Produkt", "Variante", "Anzahl", "Freitext", "Summe je Variante"]]
        previous = None
        for (product, variant, note), quantity in sorted(items[partner].items()):
            total = None if previous == (product, variant) else totals[product, variant]
            rows.append([product, variant, quantity, note, total])
            previous = (product, variant)
        write(book.create_sheet(_sheet_title(partner, used)), rows)

    head = ["Nummer", "Person", "Positionen", "Stand", *AMOUNT_HEADS]
    rows = [[*head, "beim Partner-Shop bestellt", "geliefert", "ausgegeben", "storniert"]]
    for order in orders:
        ticks = [_ticks(order, field) for field in ("ordered_at", "delivered_at", "handed_out_at")]
        start = [order.number, order.person.display_name, _positions(order), services.status(order)]
        rows.append([*start, *_amounts(order), *ticks, _date(order.cancelled_at)])
    sheet: Worksheet = book.create_sheet(ORDERS_SHEET)
    write(sheet, rows)
    return save(book)


def single_orders_xlsx(department: Department | None) -> bytes:
    """Offene (weder abgeschlossene noch stornierte) Einzelbestellungen mit Lieferadresse."""
    head = ["Nummer", "Person", "Straße", "Postleitzahl", "Ort", "Land", "Positionen", "Partner-Shop", "Stand"]
    rows: list[list[Any]] = [[*head, *AMOUNT_HEADS, "beim Partner-Shop bestellt", "verschickt"]]
    for order in _orders(round__isnull=True, department=department):
        if services.is_closed(order):
            continue
        rows.append(
            [order.number, order.person.display_name]
            + [order.address.get(name, "") for name in services.ADDRESS_FIELDS]
            + [_positions(order), "\n".join(shipment.partner for shipment in order.shipments.all())]
            + [services.status(order), *_amounts(order)]
            + [_ticks(order, "ordered_at"), _ticks(order, "delivered_at")]
        )
    book = Workbook()
    sheet: Worksheet = book.active
    sheet.title = "Einzelbestellungen"
    write(sheet, rows)
    return save(book)


def round_filename(round: OrderRound) -> str:
    return f"bestellrunde-{slugify(round.name) or round.pk}.xlsx"


def single_filename() -> str:
    return f"einzelbestellungen-{timezone.localdate().isoformat()}.xlsx"


def log_round_export(round: OrderRound, by: Any) -> None:
    text = f"Bestellrunde exportiert: „{round.name}“ {catalog.owner_name(round.department)}"
    audit.log(Area.SHOP, "export", text, actor=by)


def log_single_export(department: Department | None, by: Any) -> None:
    text = f"Offene Einzelbestellungen {catalog.owner_name(department)} exportiert"
    audit.log(Area.SHOP, "export", text, actor=by)
