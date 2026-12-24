"""Betrag bestätigen: Voraussetzungen, 0 €, Sammelbestätigung, erneutes Bestätigen, Rechte."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.shop import catalog, services

from .factories import make_order, order_round, product

pytestmark = pytest.mark.django_db

TEXT = "Bitte an die Abteilung überweisen."


@pytest.fixture
def shirt(turnen):
    return product(turnen, name="Shirt", price="10.00", single_order_allowed=True)


@pytest.fixture
def round_(turnen, shirt):
    return order_round(turnen, shirt)


def confirm(order, users, total="10.00", text=TEXT, by="turnen_head"):
    return services.confirm(order, total=Decimal(total), payment_info=text, by=users[by])


def test_confirm_requires_closed_round_and_text(users, child, shirt, round_):
    order = make_order(shirt, child, round_)
    with pytest.raises(ValidationError, match="geschlossen"):
        confirm(order, users)
    catalog.close_round(round_, by=users["turnen_head"])
    for text in ("", "  \n "):
        with pytest.raises(ValidationError, match="Zahlungsinformationen"):
            confirm(order, users, text=text)
    with pytest.raises(ValidationError):
        confirm(order, users, total="-1")
    with pytest.raises(ValidationError):
        confirm(order, users, total="1000000")
    order.refresh_from_db()
    assert order.confirmed_at is None
    change = confirm(order, users, total="12.50", text=f"  {TEXT} ")
    order.refresh_from_db()
    assert change.first and change.changed and change.new_total == Decimal("12.50")
    assert order.confirmed_total == Decimal("12.50") and order.payment_info == TEXT
    assert order.confirmed_at and order.paid_at is None and services.status(order) == "zu bezahlen"


def test_deadline_passed_counts_as_closed(users, child, shirt, turnen):
    round_ = order_round(turnen, shirt, days=-1)
    order = make_order(shirt, child, round_)
    confirm(order, users)
    order.refresh_from_db()
    assert order.confirmed_at


def test_single_order_needs_no_round(users, child, shirt):
    order = make_order(shirt, child)
    confirm(order, users)
    order.refresh_from_db()
    assert order.confirmed_total == Decimal("10.00")


def test_cancelled_order_cannot_be_confirmed(users, child, shirt):
    order = make_order(shirt, child)
    services.cancel_order(order, by=users["turnen_head"])
    with pytest.raises(ValidationError, match="storniert"):
        confirm(order, users)


@pytest.mark.parametrize("name", ["parent", "trainer", "athletics_member"])
def test_confirm_needs_shop_management(users, child, shirt, name):
    order = make_order(shirt, child)
    with pytest.raises(PermissionDenied):
        confirm(order, users, by=name)


def test_zero_total_counts_as_paid(users, child, shirt):
    order = make_order(shirt, child)
    confirm(order, users, total="0")
    order.refresh_from_db()
    assert order.paid_at and order.paid_total == Decimal("0") and services.status(order) == "bezahlt"


def test_confirm_all_skips_cancelled_and_confirmed(users, child, athletics_member, shirt, round_):
    done = make_order(shirt, users["turnen_head"].person, round_)
    gone = make_order(shirt, users["trainer"].person, round_)
    open_ = make_order(shirt, child, round_, quantity=3)
    with pytest.raises(ValidationError, match="geschlossen"):
        services.confirm_all(round_, payment_info=TEXT, by=users["turnen_head"])
    catalog.close_round(round_, by=users["turnen_head"])
    confirm(done, users, total="9.00", text="Alt")
    services.cancel_order(gone, by=users["turnen_head"])
    with pytest.raises(PermissionDenied):
        services.confirm_all(round_, payment_info=TEXT, by=users["trainer"])
    with pytest.raises(ValidationError):
        services.confirm_all(round_, payment_info=" ", by=users["turnen_head"])
    assert services.confirm_all(round_, payment_info=TEXT, by=users["turnen_head"]) == 1
    for order in (done, gone, open_):
        order.refresh_from_db()
    assert done.confirmed_total == Decimal("9.00") and done.payment_info == "Alt"
    assert gone.confirmed_at is None
    assert open_.confirmed_total == Decimal("30.00") and open_.payment_info == TEXT
    assert services.confirm_all(round_, payment_info=TEXT, by=users["turnen_head"]) == 0


def test_manager_may_process_own_order(users, shirt, turnen):
    """Leiter bestätigt und hakt die eigene Bestellung und die des vertretenen Kindes ab (Ruling)."""
    from portal.people.models import Representation

    head = users["turnen_head"]
    other = users["trainer"].person
    Representation.objects.create(representative=head.person, represented=other)
    for person in (head.person, other):
        order = make_order(shirt, person)
        confirm(order, users)
        services.set_paid(order, True, by=head)
        shipment = order.shipments.get()
        services.set_ordered(shipment, True, by=head)
        services.set_delivered(shipment, True, by=head)
        order.refresh_from_db()
        assert services.status(order) == "verschickt"


def test_change_after_paid_keeps_paid_and_logs_difference(users, child, shirt):
    order = make_order(shirt, child)
    confirm(order, users)
    services.set_paid(order, True, by=users["turnen_head"])
    paid_at = services.Order.objects.get(pk=order.pk).paid_at
    change = confirm(order, users, total="14.00", text="Neuer Text")
    assert not change.first and change.changed
    assert (change.old_total, change.new_total) == (Decimal("10.00"), Decimal("14.00"))
    order.refresh_from_db()
    assert order.paid_at == paid_at and order.paid_total == Decimal("10.00")
    assert order.previous_total == Decimal("10.00") and order.difference == Decimal("4.00")
    entry = AuditEntry.objects.filter(action="order_confirm_change").get()
    assert entry.changes["Betrag"] == ["10.00", "14.00"] and entry.person_id == child.pk
    # Unverändert: kein neuer Eintrag
    assert not confirm(order, users, total="14.00", text="Neuer Text").changed
    assert AuditEntry.objects.filter(action__startswith="order_confirm").count() == 2
    assert timezone.localtime(order.paid_at)


def test_automatic_paid_of_zero_is_reset_when_amount_rises(users, child, shirt):
    """0 € gilt automatisch als bezahlt; steigt der Betrag danach, ist wieder zu bezahlen."""
    order = make_order(shirt, child)
    confirm(order, users, total="0")
    confirm(order, users, total="12.00")
    order.refresh_from_db()
    assert order.paid_at is None and order.paid_total is None and order.difference is None
    assert services.status(order) == "zu bezahlen"
    entry = AuditEntry.objects.get(action="order_confirm_change")
    assert entry.changes["bezahlt"] == [True, False] and entry.changes["Betrag"] == ["0.00", "12.00"]
