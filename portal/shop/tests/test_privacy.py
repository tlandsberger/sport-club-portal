"""Bestellungen in der Auskunft (``services.export_person``)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from portal.shop import services
from portal.shop.models import Order, Shipment

from .factories import make_order, order_round, product, variant

pytestmark = pytest.mark.django_db

CONFIRMED = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)
PAID = datetime(2026, 11, 5, 18, 0, tzinfo=UTC)
ORDERED = datetime(2026, 11, 6, 8, 0, tzinfo=UTC)


def local(value: datetime) -> str:
    return timezone.localtime(value).isoformat()


def test_export_contains_orders(users, child, turnen):
    parent = users["parent"]
    shirt = product(turnen, name="Shirt", price="10.00", partner="Sporthaus Beispiel")
    size = variant(shirt, name="M")
    round_ = order_round(turnen, shirt, name="Winter")
    order = make_order(shirt, child, round_, quantity=2)
    order.lines.update(variant=size, variant_name="M", note="Kim", shipping_cost=Decimal("0"))
    order.created_by = parent
    order.confirmed_total = Decimal("24.00")
    order.previous_total = Decimal("20.00")
    order.paid_total = Decimal("20.00")
    order.confirmed_at = CONFIRMED
    order.paid_at = PAID
    order.payment_info = "Überweisung an den Verein, Verwendungszweck: Bestellnummer"
    order.address = {"street": "Am Bach 1", "postal_code": "12345", "city": "Musterstadt", "country": ""}
    order.save()
    Shipment.objects.filter(order=order).update(ordered_at=ORDERED)
    single = make_order(product(None, name="Tasche", price="15.00", partner="Taschenladen"), child)
    other = make_order(shirt, users["trainer"].person, round_)
    # Für das Kind aufgegeben: steht in der Auskunft des Kindes, nicht in der des Vertreters.
    assert services.export_person(parent.person) == []

    data = services.export_person(child)

    json.dumps(data)
    assert [entry["Nummer"] for entry in data] == [order.number, single.number]
    assert other.number not in {entry["Nummer"] for entry in data}
    entry = data[0]
    assert entry["Shop"] == "Abteilung Turnen"
    assert entry["Bestellrunde"] == "Winter"
    assert entry["Art"] == "Sammelbestellung"
    assert entry["Stand"] == "bezahlt"
    assert entry["Aufgegeben von"] == parent.display_name
    assert entry["Vorläufiger Betrag"] == "20.00"
    assert entry["Bestätigter Betrag"] == "24.00"
    assert entry["Betrag vorher"] == "20.00"
    assert entry["Betrag beim Bezahlen"] == "20.00"
    assert entry["Betrag bestätigt am"] == local(CONFIRMED)
    assert entry["Bezahlt am"] == local(PAID)
    assert entry["Storniert am"] is None
    assert entry["Zahlungsinformationen"] == order.payment_info
    assert entry["Lieferadresse"] == {
        "Straße und Hausnummer": "Am Bach 1",
        "Postleitzahl": "12345",
        "Ort": "Musterstadt",
        "Land": "",
    }
    assert entry["Positionen"] == [
        {
            "Produkt": "Shirt",
            "Variante": "M",
            "Partner-Shop": "Sporthaus Beispiel",
            "Anzahl": 2,
            "Preis": "10.00",
            "Versandkosten": "0.00",
            "Freitext": "Kim",
        }
    ]
    assert entry["Liefer-Stände"] == [
        {
            "Partner-Shop": "Sporthaus Beispiel",
            "beim Partner-Shop bestellt": local(ORDERED),
            "geliefert": None,
            "ausgegeben": None,
        }
    ]
    second = data[1]
    assert second["Shop"] == "Verein" and second["Bestellrunde"] is None
    assert second["Art"] == "Einzelbestellung" and second["Stand"] == "vorläufig"
    assert second["Lieferadresse"] is None and second["Aufgegeben von"] is None
    assert second["Liefer-Stände"] == [
        {"Partner-Shop": "Taschenladen", "beim Partner-Shop bestellt": None, "verschickt": None}
    ]


def test_export_cancelled_order(users, child, turnen):
    shirt = product(turnen)
    order = make_order(shirt, child)
    services.cancel_order(order, by=users["turnen_head"])

    entry = services.export_person(child)[0]

    assert entry["Stand"] == "storniert"
    assert entry["Storniert am"] is not None
    assert entry["Storniert von"] == users["turnen_head"].display_name


def test_export_query_count(users, child, turnen):
    shirt = product(turnen)
    round_ = order_round(turnen, shirt)
    make_order(shirt, child, round_)
    Order.objects.update(created_by=users["parent"])

    with CaptureQueriesContext(connection) as few:
        services.export_person(child)
    for _ in range(3):
        make_order(product(turnen, partner="Taschenladen"), child)
    Order.objects.update(created_by=users["parent"], cancelled_by=users["turnen_head"])
    with CaptureQueriesContext(connection) as many:
        data = services.export_person(child)

    assert len(data) == 4
    assert len(many) == len(few)
