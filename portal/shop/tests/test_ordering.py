"""Bestellen und Stornieren: eine Bestellung je Person und Runde, Einzelbestellung mit Versand und Adresse, Stand."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people.models import Representation
from portal.shop import services
from portal.shop.models import Order, Shipment
from portal.shop.services import LineInput

from .factories import order_round, product, variant

pytestmark = pytest.mark.django_db


def address(person, street="Musterweg 1", postal_code="12345", city="Musterstadt"):
    person.street, person.postal_code, person.city = street, postal_code, city
    person.save()
    return person


@pytest.fixture
def member(users):
    return users["trainer"].person


def place(users, member, *lines, round=None, by="trainer"):
    return services.place_order(person=member, lines=list(lines), by=users[by], round=round)


def test_round_order_one_per_person(users, turnen, member):
    shirt, suit = product(turnen, name="Shirt", price="10.00"), product(turnen, name="Anzug")
    medium = variant(shirt, "M")
    round_ = order_round(turnen, shirt, suit)
    first = place(users, member, LineInput(medium, 2), round=round_)
    second = place(users, member, LineInput(suit, 1), round=round_)
    assert first.pk == second.pk and second.number == first.number
    assert Order.objects.count() == 1
    assert [(line.product_name, line.quantity) for line in second.lines.all()] == [("Anzug", 1)]
    assert second.estimated_total == Decimal("40.00")
    assert second.created_by == users["trainer"] and second.department == turnen and second.address == {}
    entries = AuditEntry.objects.filter(area="shop", person_id=member.pk).order_by("pk")
    assert [entry.action for entry in entries] == ["order_place", "order_change"]
    # Unverändert abschicken protokolliert nichts
    place(users, member, LineInput(suit, 1), round=round_)
    assert entries.count() == 2


def test_round_order_constraint_race_replaces(users, turnen, member, monkeypatch):
    """Zweiter Tab hat die Bestellung zwischen Suchen und Anlegen angelegt: der Constraint greift, der Service
    wiederholt und ersetzt die Positionen."""
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    place(users, member, LineInput(suit, 1), round=round_)
    original = services._existing_order
    calls = []

    def stale(*args):
        calls.append(1)
        return None if len(calls) == 1 else original(*args)

    monkeypatch.setattr(services, "_existing_order", stale)
    order = place(users, member, LineInput(suit, 3), round=round_)
    assert Order.objects.count() == 1 and order.lines.get().quantity == 3 and len(calls) == 2


def test_integrity_error_without_cause_is_raised(users, turnen, member, monkeypatch):
    suit = product(turnen)

    def broken(*args, **kwargs):
        raise IntegrityError("kaputt")

    monkeypatch.setattr(Order.objects, "create", broken)
    with pytest.raises(IntegrityError):
        place(users, member, LineInput(suit, 1), round=order_round(turnen, suit))


def test_round_order_after_deadline_refused(users, turnen, member):
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    round_.closes_at = timezone.now() - timedelta(seconds=1)
    round_.save()
    with pytest.raises(ValidationError, match=r"Die Bestellrunde ist geschlossen\."):
        place(users, member, LineInput(suit, 1), round=round_)
    assert not Order.objects.exists()


def test_round_order_checks_current_round_state(users, turnen, member):
    """Die Runde wurde geschlossen, während das Formular offen war (veraltetes Objekt)."""
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    type(round_).objects.filter(pk=round_.pk).update(closed_at=timezone.now())
    with pytest.raises(ValidationError, match=r"Die Bestellrunde ist geschlossen\."):
        place(users, member, LineInput(suit, 1), round=round_)
    assert not Order.objects.exists()


def test_round_order_only_products_of_round(users, turnen, member):
    suit, other = product(turnen), product(turnen, name="Kappe", single_order_allowed=True)
    round_ = order_round(turnen, suit)
    with pytest.raises(ValidationError, match="nicht Teil der Bestellrunde"):
        place(users, member, LineInput(other, 1), round=round_)


def test_collective_only_product_not_single_orderable(users, turnen, member):
    address(member)
    with pytest.raises(ValidationError, match="nur in einer Bestellrunde"):
        place(users, member, LineInput(product(turnen), 1))
    assert not Order.objects.exists()


def test_inactive_product_and_department_refused(users, turnen, member):
    address(member)
    inactive = product(turnen, is_active=False, single_order_allowed=True)
    with pytest.raises(ValidationError, match="nicht mehr bestellbar"):
        place(users, member, LineInput(inactive, 1))
    item = product(turnen, name="Kappe", single_order_allowed=True)
    turnen.is_active = False
    turnen.save()
    with pytest.raises(PermissionDenied):
        place(users, member, LineInput(item, 1))


def test_only_orderable_persons(users, turnen, athletics, child, member):
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    with pytest.raises(PermissionDenied):
        place(users, child, LineInput(suit, 1), round=round_, by="trainer")
    assert place(users, child, LineInput(suit, 1), round=round_, by="parent").person == child
    spikes = product(athletics, name="Spikes")
    with pytest.raises(PermissionDenied):
        place(users, member, LineInput(spikes, 1), round=order_round(athletics, spikes))


def test_line_checks(users, turnen, athletics, member):
    shirt = product(turnen, name="Shirt", single_order_allowed=True)
    medium = variant(shirt, "M")
    cap = product(turnen, name="Kappe", single_order_allowed=True)
    club = product(None, name="Schal", single_order_allowed=True)
    address(member)
    for lines, message in [
        ([], "mindestens ein Produkt"),
        ([LineInput(medium, 0)], "Anzahl"),
        ([LineInput(shirt, 1)], "Wähle eine Variante"),
        ([LineInput(cap, 1, "Kim")], "keinen Freitext"),
        ([LineInput(medium, 1), LineInput(club, 1)], "einem Anbieter"),
    ]:
        with pytest.raises(ValidationError, match=message):
            place(users, member, *lines)
    assert not Order.objects.exists()


def test_amount_limit(users, turnen, member):
    item = product(turnen, price="999999.99")
    with pytest.raises(ValidationError, match="zu hoch"):
        place(users, member, LineInput(item, 2), round=order_round(turnen, item))


def test_single_order_needs_address(users, turnen, member):
    item = product(turnen, single_order_allowed=True)
    for missing in ("street", "postal_code", "city"):
        address(member, **{missing: ""})
        with pytest.raises(ValidationError, match="Adresse"):
            place(users, member, LineInput(item, 1))
    assert not Order.objects.exists()


def test_address_snapshot(users, turnen, member):
    item = product(turnen, single_order_allowed=True)
    address(member)
    order = place(users, member, LineInput(item, 1))
    address(member, street="Neue Straße 2")
    order.refresh_from_db()
    assert order.address["street"] == "Musterweg 1"
    assert order.address["postal_code"] == "12345" and order.address["city"] == "Musterstadt"
    # Jede Einzelbestellung ist ein neuer Vorgang
    assert place(users, member, LineInput(item, 1)).pk != order.pk


def test_shipping_once_per_product(users, turnen, member):
    a = product(turnen, name="A", price="10.00", single_order_allowed=True, shipping_cost=Decimal("4.90"))
    b = product(turnen, name="B", price="20.00", single_order_allowed=True, shipping_cost=Decimal("0"))
    small, large = variant(a, "S"), variant(a, "L", position=1)
    order = place(users, address(member), LineInput(small, 1), LineInput(large, 1), LineInput(b, 1))
    assert [line.shipping_cost for line in order.lines.all()] == [Decimal("4.90"), Decimal("0"), Decimal("0")]
    assert order.estimated_total == Decimal("44.90")


def test_no_shipping_in_round(users, turnen, member):
    item = product(turnen, price="10.00", single_order_allowed=True, shipping_cost=Decimal("4.90"))
    order = place(users, member, LineInput(item, 1), round=order_round(turnen, item))
    assert order.estimated_total == Decimal("10.00")


def test_estimated_total_uses_variant_price(users, turnen, member):
    shirt = product(turnen, price="10.00", note_label="Namensdruck")
    medium, large = variant(shirt, "M"), variant(shirt, "XL", price="12.50", position=1)
    order = place(users, member, LineInput(medium, 1), LineInput(large, 2, " Kim "), round=order_round(turnen, shirt))
    assert order.estimated_total == Decimal("35.00")
    line = order.lines.all()[1]
    assert (line.variant_name, line.unit_price, line.note, line.partner) == (
        "XL",
        Decimal("12.50"),
        "Kim",
        "Sporthaus Beispiel",
    )
    # Schnappschuss
    large.delete()
    shirt.name = "Neu"
    shirt.save()
    line.refresh_from_db()
    assert line.product_name == "Trainingsanzug" and line.variant_name == "XL" and line.variant is None


def test_shipments_per_partner(users, turnen, member):
    a, b = product(turnen, name="A"), product(turnen, name="B", partner="Textildruck Muster")
    c = product(turnen, name="C")
    round_ = order_round(turnen, a, b, c)
    order = place(users, member, LineInput(a, 1), LineInput(b, 1), LineInput(c, 1), round=round_)
    assert [s.partner for s in order.shipments.all()] == ["Sporthaus Beispiel", "Textildruck Muster"]
    place(users, member, LineInput(b, 1), round=round_)
    assert [s.partner for s in order.shipments.all()] == ["Textildruck Muster"]


def test_member_cannot_change_confirmed_or_ordered_order(users, turnen, member):
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    order = place(users, member, LineInput(suit, 1), round=round_)
    for confirmed, ordered in ((timezone.now(), None), (None, timezone.now())):
        Order.objects.filter(pk=order.pk).update(confirmed_at=confirmed)
        Shipment.objects.filter(order=order).update(ordered_at=ordered)
        with pytest.raises(ValidationError, match="nicht mehr ändern"):
            place(users, member, LineInput(suit, 2), round=round_)
    assert order.lines.get().quantity == 1


def test_cancelled_round_order_can_be_placed_again(users, turnen, member):
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    order = place(users, member, LineInput(suit, 1), round=round_)
    services.cancel_order(order, by=users["trainer"])
    again = place(users, member, LineInput(suit, 1), round=round_)
    assert again.pk == order.pk and again.cancelled_at is None and again.cancelled_by is None


def test_order_number_sequence_per_year(users, turnen, member, monkeypatch):
    item = product(turnen, single_order_allowed=True)
    address(member)
    year = timezone.localdate().year
    Order.objects.create(department=turnen, person=member, number=f"{year - 1}-0007", estimated_total=1)
    numbers = [place(users, member, LineInput(item, 1)).number for _ in range(2)]
    assert numbers == [f"{year}-0001", f"{year}-0002"]
    Order.objects.create(department=turnen, person=member, number=f"{year}-9999", estimated_total=1)
    Order.objects.create(department=turnen, person=member, number=f"{year}-10000", estimated_total=1)
    assert place(users, member, LineInput(item, 1)).number == f"{year}-10001"


def test_cancel_rules(users, turnen, child):
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    order = place(users, child, LineInput(suit, 1), round=round_, by="parent")
    with pytest.raises(PermissionDenied):
        services.cancel_order(order, by=users["trainer"])
    services.cancel_order(order, by=users["parent"])
    order.refresh_from_db()
    assert order.cancelled_at and order.cancelled_by == users["parent"]
    assert AuditEntry.objects.filter(area="shop", action="order_cancel", person_id=child.pk).count() == 1
    services.cancel_order(order, by=users["parent"])  # schon storniert: nichts
    assert AuditEntry.objects.filter(area="shop", action="order_cancel").count() == 1

    for field in ("confirmed", "ordered"):
        order = place(users, child, LineInput(suit, 1), round=round_, by="parent")
        if field == "confirmed":
            Order.objects.filter(pk=order.pk).update(confirmed_at=timezone.now())
        else:
            Shipment.objects.filter(order=order).update(ordered_at=timezone.now())
        with pytest.raises(ValidationError, match="nicht mehr stornieren"):
            services.cancel_order(order, by=users["parent"])
        order.refresh_from_db()
        assert not services.can_cancel(order, users["parent"])
        assert services.can_cancel(order, users["turnen_head"])
        services.cancel_order(order, by=users["turnen_head"])
        order.refresh_from_db()
        assert order.cancelled_at
        Order.objects.filter(pk=order.pk).update(cancelled_at=None, confirmed_at=None)
        Shipment.objects.filter(order=order).update(ordered_at=None)

    # Abgeschlossen storniert auch die Leitung nicht
    Order.objects.filter(pk=order.pk).update(confirmed_at=timezone.now(), paid_at=timezone.now())
    Shipment.objects.filter(order=order).update(handed_out_at=timezone.now())
    with pytest.raises(ValidationError):
        services.cancel_order(order, by=users["turnen_head"])


def test_status_and_closed(users, turnen, member):
    a, b = product(turnen, name="A"), product(turnen, name="B", partner="Textildruck Muster")
    order = place(users, member, LineInput(a, 1), LineInput(b, 1), round=order_round(turnen, a, b))
    now = timezone.now()

    def state():
        fresh = Order.objects.get(pk=order.pk)
        return services.status(fresh), services.is_closed(fresh)

    assert state() == ("vorläufig", False)
    Order.objects.filter(pk=order.pk).update(confirmed_at=now)
    assert state() == ("zu bezahlen", False)
    Order.objects.filter(pk=order.pk).update(paid_at=now)
    first, second = order.shipments.all()
    Shipment.objects.filter(pk=first.pk).update(handed_out_at=now)
    assert state() == ("bezahlt", False)
    Shipment.objects.filter(pk=second.pk).update(handed_out_at=now)
    assert state() == ("ausgegeben", True)
    Order.objects.filter(pk=order.pk).update(cancelled_at=now)
    assert state() == ("storniert", True)

    single = product(turnen, name="C", single_order_allowed=True)
    order = place(users, address(member), LineInput(single, 1))
    Order.objects.filter(pk=order.pk).update(confirmed_at=now, paid_at=now)
    assert state() == ("bezahlt", False)
    Shipment.objects.filter(order=order).update(delivered_at=now)
    assert state() == ("verschickt", True)


def test_deleted_order_number_is_not_reused(users, turnen, member):
    item = product(turnen, single_order_allowed=True)
    address(member)
    year = timezone.localdate().year
    first, second = place(users, member, LineInput(item, 1)), place(users, member, LineInput(item, 1))
    second.delete()
    assert place(users, member, LineInput(item, 1)).number == f"{year}-0003"
    Order.objects.all().delete()
    assert place(users, member, LineInput(item, 1)).number == f"{year}-0004"
    assert first.number == f"{year}-0001"


def test_change_keeps_created_by(users, turnen, child):
    suit = product(turnen)
    round_ = order_round(turnen, suit)
    place(users, child, LineInput(suit, 1), round=round_, by="parent")
    Representation.objects.create(representative=users["turnen_head"].person, represented=child)
    order = place(users, child, LineInput(suit, 2), round=round_, by="turnen_head")
    order.refresh_from_db()
    assert order.lines.get().quantity == 2 and order.created_by == users["parent"]


def test_member_adds_nothing_at_an_ordered_partner(users, turnen, member, child):
    """Ist bei einem Partner-Shop für die Runde schon bestellt, kommt dort auch von Mitgliedern nichts mehr dazu."""
    shirt = product(turnen, name="Shirt", price="10.00")
    cap = product(turnen, name="Kappe", partner="Textildruck Muster")
    round_ = order_round(turnen, shirt, cap)
    mine = place(users, member, LineInput(shirt, 2), round=round_)
    other = services.place_order(person=child, lines=[LineInput(shirt, 1)], by=users["parent"], round=round_)
    services.set_ordered(other.shipments.get(), True, by=users["turnen_head"])
    message = "Bei Sporthaus Beispiel ist schon beim Partner-Shop bestellt"
    # Neue Bestellung, mehr von Vorhandenem, neues Produkt bei diesem Partner-Shop
    with pytest.raises(ValidationError, match=message):
        place(users, users["turnen_head"].person, LineInput(shirt, 1), round=round_, by="turnen_head")
    with pytest.raises(ValidationError, match=message):
        place(users, member, LineInput(shirt, 3), round=round_)
    assert Order.objects.count() == 2 and mine.lines.get().quantity == 2
    # Anderer Partner-Shop dazu, Vorhandenes bleibt oder wird weniger
    place(users, member, LineInput(shirt, 2), LineInput(cap, 1), round=round_)
    place(users, member, LineInput(shirt, 1), LineInput(cap, 2), round=round_)
    assert [line.quantity for line in mine.lines.all()] == [1, 2]
    # Eine stornierte Bestellung zählt nicht als vorhanden
    services.cancel_order(mine, by=users["trainer"])
    with pytest.raises(ValidationError, match=message):
        place(users, member, LineInput(shirt, 1), round=round_)
