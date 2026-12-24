"""Haken (Tabelle der Spec), Sammelaktionen je Partner-Shop, Positionen ändern und Anlegen durch die Leitung."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people.models import Person
from portal.shop import catalog, services
from portal.shop.models import Order, OrderLine, Shipment
from portal.shop.services import KeptLine, LineInput

from .factories import make_order, order_round, product, variant

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture
def shirt(turnen):
    return product(turnen, name="Shirt", price="10.00", single_order_allowed=True, shipping_cost=Decimal("4.90"))


@pytest.fixture
def cap(turnen):
    return product(turnen, name="Kappe", price="8.00", partner="Textildruck Muster")


@pytest.fixture
def round_(turnen, shirt, cap):
    return order_round(turnen, shirt, cap)


@pytest.fixture
def head(users):
    return users["turnen_head"]


def fresh(obj):
    return type(obj).objects.get(pk=obj.pk)


def confirm(order, head):
    services.confirm(order, total=order.estimated_total, payment_info="Text", by=head)


def test_step_order_rules(child, shirt, round_, head):
    order = make_order(shirt, child, round_)
    shipment = order.shipments.get()
    with pytest.raises(ValidationError):
        services.set_paid(order, True, by=head)
    # „bestellt“ ist vor dem Bestätigen erlaubt
    assert services.set_ordered(shipment, True, by=head)
    assert not services.set_ordered(shipment, True, by=head)
    with pytest.raises(ValidationError):
        services.set_handed_out(shipment, True, by=head)
    catalog.close_round(round_, by=head)
    confirm(order, head)
    assert services.set_paid(order, True, by=head)
    assert services.set_delivered(shipment, True, by=head)
    assert services.set_handed_out(shipment, True, by=head)
    assert services.status(fresh(order)) == "ausgegeben"
    # Rücknahme nur von hinten
    with pytest.raises(ValidationError):
        services.set_delivered(shipment, False, by=head)
    with pytest.raises(ValidationError):
        services.set_ordered(shipment, False, by=head)
    assert services.set_handed_out(shipment, False, by=head)
    with pytest.raises(ValidationError):
        services.set_ordered(shipment, False, by=head)
    assert services.set_delivered(shipment, False, by=head)
    assert services.set_ordered(shipment, False, by=head)
    assert services.set_paid(order, False, by=head)
    order, shipment = fresh(order), fresh(shipment)
    assert not (order.paid_at or order.paid_total or shipment.ordered_at or shipment.delivered_at)
    assert AuditEntry.objects.filter(action="order_step", person_id=child.pk).count() == 8


def test_delivered_needs_ordered_and_handed_out_only_for_rounds(child, shirt, head):
    order = make_order(shirt, child)
    shipment = order.shipments.get()
    with pytest.raises(ValidationError):
        services.set_delivered(shipment, True, by=head)
    services.set_ordered(shipment, True, by=head)
    services.set_delivered(shipment, True, by=head)
    with pytest.raises(ValidationError):
        services.set_handed_out(shipment, True, by=head)


def test_no_steps_on_cancelled_order(child, shirt, head):
    order = make_order(shirt, child)
    services.cancel_order(order, by=head)
    with pytest.raises(ValidationError):
        services.set_ordered(order.shipments.get(), True, by=head)


@pytest.mark.parametrize("name", ["parent", "trainer", "athletics_member"])
def test_steps_need_shop_management(users, child, shirt, name):
    order = make_order(shirt, child)
    with pytest.raises(PermissionDenied):
        services.set_ordered(order.shipments.get(), True, by=users[name])
    with pytest.raises(PermissionDenied):
        services.set_paid(order, False, by=users[name])
    with pytest.raises(PermissionDenied):
        services.mark_partner(None, shirt.partner, "ordered", by=users[name], department=shirt.department)


def test_mark_partner_only_affects_that_partner(users, child, shirt, cap, round_, head):
    first = make_order(shirt, child, round_)
    Shipment.objects.create(order=first, partner=cap.partner)
    second = make_order(shirt, users["trainer"].person, round_)
    gone = make_order(shirt, users["turnen_admin"].person, round_)
    services.cancel_order(gone, by=head)
    single = make_order(shirt, child)

    assert services.mark_partner(round_, shirt.partner, "ordered", by=head) == 2
    assert services.mark_partner(round_, shirt.partner, "ordered", by=head) == 0
    done = set(Shipment.objects.filter(ordered_at__isnull=False).values_list("order_id", "partner"))
    assert done == {(first.pk, shirt.partner), (second.pk, shirt.partner)}
    # „geliefert“ nur, wo bestellt ist
    assert services.mark_partner(round_, cap.partner, "delivered", by=head) == 0
    assert services.mark_partner(round_, shirt.partner, "delivered", by=head) == 2
    assert single.shipments.get().ordered_at is None
    assert services.mark_partner(None, shirt.partner, "ordered", by=head, department=shirt.department) == 1
    assert fresh(single).shipments.get().ordered_at
    with pytest.raises(ValidationError):
        services.mark_partner(round_, shirt.partner, "handed_out", by=head)


def test_update_lines_keeps_snapshots_and_confirmed_total(child, shirt, cap, round_, head):
    order = make_order(shirt, child, round_, quantity=2)
    catalog.close_round(round_, by=head)
    confirm(order, head)
    shirt.price, shirt.name, shirt.is_active = Decimal("99.00"), "Neu", False
    shirt.save()
    line = order.lines.get()
    change = services.update_lines(order, [KeptLine(line, 1), LineInput(cap, 2)], by=head)
    order = fresh(order)
    assert change.changed and order.estimated_total == Decimal("26.00")
    assert order.confirmed_total == Decimal("20.00")
    assert [(item.product_name, item.quantity, item.unit_price) for item in order.lines.all()] == [
        ("Shirt", 1, Decimal("10.00")),
        ("Kappe", 2, Decimal("8.00")),
    ]
    assert set(order.shipments.values_list("partner", flat=True)) == {shirt.partner, cap.partner}
    entry = AuditEntry.objects.get(action="order_change")
    assert entry.changes["Vorläufiger Betrag"] == ["20.00", "26.00"]
    assert not services.update_lines(
        order, [KeptLine(item, item.quantity, item.note) for item in order.lines.all()], by=head
    ).changed
    with pytest.raises(ValidationError):
        services.update_lines(order, [KeptLine(item, 0) for item in order.lines.all()], by=head)


def test_update_lines_rejects_foreign_and_unoffered(users, child, shirt, round_, head, turnen, athletics):
    order = make_order(shirt, child, round_)
    kept = KeptLine(order.lines.get(), 1)
    for item in (product(athletics, name="Fremd"), product(turnen, name="Nicht in der Runde")):
        with pytest.raises(ValidationError):
            services.update_lines(order, [kept, LineInput(item, 1)], by=head)
    with pytest.raises(PermissionDenied):
        services.update_lines(order, [kept], by=users["parent"])


def test_update_lines_single_order_shipping_once_per_product(child, shirt, head):
    size_m, size_l = variant(shirt, "M"), variant(shirt, "L", position=1)
    order = services.create_for(_addressed(child), [LineInput(size_m, 1)], by=head)
    line = order.lines.get()
    services.update_lines(order, [KeptLine(line, 1), LineInput(size_l, 1)], by=head)
    assert fresh(order).estimated_total == Decimal("24.90")
    assert sum(item.shipping_cost for item in OrderLine.objects.all()) == Decimal("4.90")


def _addressed(person):
    person.street, person.postal_code, person.city = "Weg 1", "12345", "Musterstadt"
    person.save()
    return person


def test_create_for_after_deadline_until_ordered(users, child, athletics_member, shirt, cap, turnen, head):
    round_ = order_round(turnen, shirt, cap, days=-1)
    catalog.close_round(round_, by=head)
    other = make_order(shirt, users["trainer"].person, round_)
    services.set_ordered(other.shipments.get(), True, by=head)
    with pytest.raises(ValidationError, match="Partner-Shop bestellt"):
        services.create_for(child, [LineInput(shirt, 1)], by=head, round=round_)
    order = services.create_for(child, [LineInput(cap, 1)], by=head, round=round_)
    assert order.created_by == head and order.round == round_ and order.estimated_total == Decimal("8.00")
    assert order.shipments.get().partner == cap.partner
    with pytest.raises(ValidationError, match="schon eine Bestellung"):
        services.create_for(child, [LineInput(cap, 2)], by=head, round=round_)
    with pytest.raises(PermissionDenied):
        services.create_for(child, [LineInput(cap, 1)], by=users["parent"], round=round_)
    with pytest.raises(PermissionDenied):
        services.create_for(athletics_member, [LineInput(cap, 1)], by=head, round=round_)


def test_create_for_revives_cancelled_order_unconfirmed(child, cap, turnen, head):
    round_ = order_round(turnen, cap, days=-1)
    catalog.close_round(round_, by=head)
    order = make_order(cap, child, round_)
    confirm(order, head)
    services.cancel_order(order, by=head)
    again = services.create_for(child, [LineInput(cap, 2)], by=head, round=round_)
    assert again.pk == order.pk
    again = Order.objects.get()
    assert not (again.cancelled_at or again.confirmed_at or again.confirmed_total or again.payment_info)
    assert again.estimated_total == Decimal("16.00")


def test_create_for_single_order_needs_address(child, shirt, cap, head):
    with pytest.raises(ValidationError, match="Adresse"):
        services.create_for(child, [LineInput(shirt, 1)], by=head)
    _addressed(child)
    with pytest.raises(ValidationError, match="Bestellrunde"):
        services.create_for(child, [LineInput(cap, 1)], by=head)
    order = services.create_for(child, [LineInput(shirt, 1)], by=head)
    assert order.address["city"] == "Musterstadt" and order.estimated_total == Decimal("14.90")
    assert timezone.localtime(order.created_at)


def test_update_lines_keeps_old_shipping_cost(child, turnen, head):
    free = product(turnen, name="Gratis Versand", price="10.00", single_order_allowed=True)
    size_m, size_l = variant(free, "M"), variant(free, "L", position=1)
    order = services.create_for(_addressed(child), [LineInput(size_m, 1)], by=head)
    free.shipping_cost = Decimal("4.90")
    free.save()
    services.update_lines(order, [KeptLine(order.lines.get(), 1), LineInput(size_l, 1)], by=head)
    assert fresh(order).estimated_total == Decimal("20.00")


def test_update_lines_adds_nothing_at_an_ordered_partner(child, shirt, cap, turnen, head):
    round_ = order_round(turnen, shirt, cap)
    order = make_order(shirt, child, round_, quantity=2)
    services.set_ordered(order.shipments.get(), True, by=head)
    line = order.lines.get()
    with pytest.raises(ValidationError, match="schon beim Partner-Shop bestellt"):
        services.update_lines(order, [KeptLine(line, 2), LineInput(shirt, 1)], by=head)
    assert order.lines.get().quantity == 2
    with pytest.raises(ValidationError, match="schon beim Partner-Shop bestellt"):
        services.update_lines(order, [KeptLine(line, 3)], by=head)
    assert order.lines.get().quantity == 2
    # Verringern und ein anderer Partner-Shop gehen, danach auch das Entfernen
    assert services.update_lines(order, [KeptLine(order.lines.get(), 1), LineInput(cap, 1)], by=head).changed
    kept = [KeptLine(item, 1 if item.partner == cap.partner else 0) for item in order.lines.all()]
    assert services.update_lines(order, kept, by=head).changed
    assert order.lines.get().partner == cap.partner


@pytest.mark.parametrize("step", ["ordered", "delivered"])
def test_mark_partner_reads_a_fixed_number_of_queries(users, child, shirt, turnen, head, step):
    """Geschrieben wird je Bestellung (Haken und Protokoll), gelesen nicht."""

    def reads(count):
        round_ = order_round(turnen, shirt, name=f"Runde {count}")
        for index in range(count):
            person = Person.objects.create(first_name=f"P{index}", last_name="Muster")
            shipment = make_order(shirt, person, round_).shipments.get()
            if step == "delivered":
                services.set_ordered(shipment, True, by=head)
        user = User.objects.get(pk=head.pk)
        with CaptureQueriesContext(connection) as context:
            assert services.mark_partner(round_, shirt.partner, step, by=user) == count
        return sum(query["sql"].startswith("SELECT") for query in context.captured_queries)

    assert reads(1) == reads(10)


def test_update_lines_locks_partners_ordered_in_the_round(users, child, shirt, cap, round_, head):
    """Wie beim Anlegen: Ist in der Runde (bei irgendeiner Bestellung) beim Partner-Shop bestellt, kommt auch in
    anderen Bestellungen der Runde dort nichts mehr dazu; Verringern, Entfernen und andere Partner-Shops gehen."""
    order = make_order(shirt, child, round_, quantity=2)
    other = make_order(shirt, users["trainer"].person, round_)
    services.set_ordered(other.shipments.get(), True, by=head)
    line = order.lines.get()
    with pytest.raises(ValidationError, match="schon beim Partner-Shop bestellt"):
        services.update_lines(order, [KeptLine(line, 3)], by=head)
    with pytest.raises(ValidationError, match="schon beim Partner-Shop bestellt"):
        services.update_lines(order, [KeptLine(line, 2), LineInput(variant(shirt, "XL"), 1)], by=head)
    assert fresh(order).estimated_total == Decimal("20.00")
    assert services.update_lines(order, [KeptLine(line, 1), LineInput(cap, 1)], by=head).changed


def test_update_lines_single_orders_lock_per_order(users, child, shirt, head):
    """Einzelbestellungen: „beim Partner-Shop bestellt“ einer anderen Einzelbestellung sperrt nichts."""
    order = services.create_for(_addressed(child), [LineInput(shirt, 1)], by=head)
    other = services.create_for(_addressed(users["trainer"].person), [LineInput(shirt, 1)], by=head)
    services.set_ordered(other.shipments.get(), True, by=head)
    assert services.update_lines(order, [KeptLine(order.lines.get(), 2)], by=head).changed


def test_removing_an_ordered_partner_is_logged(child, shirt, turnen, head):
    """Fallen alle Positionen eines Partner-Shops weg, für den „beim Partner-Shop bestellt“ gesetzt ist, hält das
    Protokoll den entfallenen Liefer-Stand fest; neu Ergänztes bekommt einen offenen Liefer-Stand."""
    other = product(turnen, name="Tasche", price="5.00", partner="Textildruck Muster", single_order_allowed=True)
    order = services.create_for(_addressed(child), [LineInput(shirt, 1), LineInput(other, 1)], by=head)
    services.set_ordered(order.shipments.get(partner=shirt.partner), True, by=head)
    kept = [KeptLine(line, 0 if line.partner == shirt.partner else 1) for line in order.lines.all()]
    services.update_lines(order, kept, by=head)
    entry = AuditEntry.objects.filter(action="order_change").latest("pk")
    dropped, after = entry.changes["Liefer-Stand entfallen"]
    assert dropped == f"{shirt.partner}: beim Partner-Shop bestellt am {timezone.localdate():%d.%m.%Y}"
    assert after is None
    services.update_lines(order, [KeptLine(order.lines.get(), 1), LineInput(shirt, 1)], by=head)
    assert fresh(order).shipments.get(partner=shirt.partner).ordered_at is None
    assert "Liefer-Stand entfallen" not in AuditEntry.objects.filter(action="order_change").latest("pk").changes
