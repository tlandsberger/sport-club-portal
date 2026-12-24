"""Benachrichtigungen im Shop (``shop.notices``): Anlässe, Empfänger, Texte, nie an den Handelnden."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.events.tests import factories as f
from portal.notifications.models import SentNotification
from portal.people.services import recipients_of
from portal.shop import catalog, rights, services
from portal.shop.models import OrderRound
from portal.shop.services import KeptLine, LineInput

from .factories import make_order, order_round, product

pytestmark = pytest.mark.django_db

TEXT = "Bitte überweisen.\nIBAN DE00 1234"


@pytest.fixture
def shirt(turnen):
    return product(turnen, name="Shirt", price="10.00", single_order_allowed=True)


@pytest.fixture
def send(django_capture_on_commit_callbacks, mailoutbox):
    """Führt ``action`` aus und liefert die dabei verschickten Mails."""

    def run(action):
        before = len(mailoutbox)
        with django_capture_on_commit_callbacks(execute=True):
            action()
        return mailoutbox[before:]

    return run


def to(mails) -> list[str]:
    return sorted(address for mail in mails for address in mail.to)


def keys() -> list[str]:
    return sorted(SentNotification.objects.values_list("key", flat=True))


def confirm(order, user, total="10.00", text=TEXT):
    return services.confirm(order, total=Decimal(total), payment_info=text, by=user)


def test_confirmed_goes_to_representative_with_amount_and_payment_info(users, child, shirt, send):
    order = make_order(shirt, child)
    (mail,) = send(lambda: confirm(order, users["turnen_head"]))
    assert mail.to == ["parent@example.org"]
    assert "Betrag bestätigt" in mail.subject
    for part in (order.number, "10,00 €", "Bitte überweisen.", "IBAN DE00 1234"):
        assert part in mail.body
    html = mail.alternatives[0][0]
    assert "Bitte überweisen.<br>IBAN DE00 1234" in html
    assert reverse("my_order", args=[order.pk]) in mail.body
    (key,) = keys()
    assert key.startswith(f"shop:confirmed:{order.pk}:") and key.endswith(f":{users['parent'].pk}")


def test_confirmed_again_shows_old_and_new(users, child, shirt, send):
    order = make_order(shirt, child)
    send(lambda: confirm(order, users["turnen_head"]))
    assert send(lambda: confirm(order, users["turnen_head"])) == []
    (mail,) = send(lambda: confirm(order, users["turnen_head"], total="8.50"))
    assert "Betrag geändert" in mail.subject and "10,00 € → 8,50 €" in mail.body and "IBAN" in mail.body
    (mail,) = send(lambda: confirm(order, users["turnen_head"], total="8.50", text="Bar bezahlen."))
    assert "Zahlungsinformationen geändert" in mail.subject and "Bar bezahlen." in mail.body
    (mail,) = send(lambda: confirm(order, users["turnen_head"], total="10.00", text="Bar bezahlen."))
    assert "8,50 € → 10,00 €" in mail.body


def test_no_notice_to_the_acting_user(users, shirt, send):
    order = make_order(shirt, users["turnen_head"].person)
    assert send(lambda: confirm(order, users["turnen_head"])) == []
    assert send(lambda: services.cancel_order(order, by=users["turnen_head"])) == []


def test_confirm_all_notifies_each_order(users, child, turnen, shirt, send):
    round_ = order_round(turnen, shirt)
    make_order(shirt, child, round_)
    make_order(shirt, users["trainer"].person, round_)
    catalog.close_round(round_, by=users["turnen_head"])
    mails = send(lambda: services.confirm_all(round_, payment_info=TEXT, by=users["turnen_head"]))
    assert to(mails) == ["parent@example.org", "trainer@example.org"]


def test_changed_positions(users, child, shirt, send):
    order = make_order(shirt, child, quantity=2)
    line = order.lines.get()
    (mail,) = send(lambda: services.update_lines(order, [KeptLine(line, 1)], by=users["turnen_head"]))
    assert mail.to == ["parent@example.org"] and "Bestellung geändert" in mail.subject
    for part in (order.number, "Vorher: 2 × Shirt", "Nachher: 1 × Shirt", "20,00 € → 10,00 €"):
        assert part in mail.body
    assert "Den neuen Betrag bestätigt die Leitung." not in mail.body
    line = order.lines.get()
    assert send(lambda: services.update_lines(order, [KeptLine(line, 1)], by=users["turnen_head"])) == []


def test_changed_positions_of_confirmed_order(users, child, shirt, send):
    order = make_order(shirt, child, quantity=2)
    confirm(order, users["turnen_head"], total="20.00")
    line = order.lines.get()
    (mail,) = send(lambda: services.update_lines(order, [KeptLine(line, 1)], by=users["turnen_head"]))
    assert "Den neuen Betrag bestätigt die Leitung." in mail.body


def test_confirm_all_loads_persons_with_the_orders(users, turnen, shirt):
    def person_queries(count: int) -> int:
        round_ = order_round(turnen, shirt, name=f"Runde {count}")
        for index in range(count):
            make_order(shirt, f.member(turnen, first=f"P{count}-{index}"), round_)
        catalog.close_round(round_, by=users["turnen_head"])
        with CaptureQueriesContext(connection) as queries:
            assert services.confirm_all(round_, payment_info=TEXT, by=users["turnen_head"]) == count
        return sum('FROM "people_person"' in query["sql"] for query in queries)

    assert person_queries(3) == person_queries(1)


def test_delivered_per_partner_in_round(users, child, turnen, shirt, send):
    cap = product(turnen, name="Kappe", partner="Zweiter Laden")
    order = make_order(shirt, child, order_round(turnen, shirt, cap))
    order.shipments.create(partner="Zweiter Laden")
    first, second = order.shipments.get(partner=shirt.partner), order.shipments.get(partner="Zweiter Laden")
    head = users["turnen_head"]
    for shipment in (first, second):
        assert send(lambda s=shipment: services.set_ordered(s, True, by=head)) == []
    (mail,) = send(lambda: services.set_delivered(first, True, by=head))
    assert mail.to == ["parent@example.org"]
    assert "liegt zur Ausgabe bereit" in mail.body and shirt.partner in mail.body and order.number in mail.body
    assert keys() == [f"shop:delivered:{order.pk}:{first.pk}:{users['parent'].pk}"]
    (mail,) = send(
        lambda: services.mark_partner(order.round, "Zweiter Laden", "delivered", by=head),
    )
    assert "Zweiter Laden" in mail.body
    services.set_delivered(first, False, by=head)
    assert send(lambda: services.set_delivered(first, True, by=head)) == []
    assert send(lambda: services.set_handed_out(first, True, by=head)) == []


def test_single_order_is_shipped(users, child, shirt, send):
    order = make_order(shirt, child)
    shipment = order.shipments.get()
    services.set_ordered(shipment, True, by=users["turnen_head"])
    (mail,) = send(lambda: services.set_delivered(shipment, True, by=users["turnen_head"]))
    assert "verschickt" in mail.body and "Ausgabe" not in mail.body
    assert keys() == [f"shop:shipped:{order.pk}:{shipment.pk}:{users['parent'].pk}"]


def test_cancelled_by_manager_only(users, child, shirt, send):
    order = make_order(shirt, child)
    assert send(lambda: services.cancel_order(order, by=users["parent"])) == []
    order = make_order(shirt, child)
    (mail,) = send(lambda: services.cancel_order(order, by=users["turnen_head"]))
    assert mail.to == ["parent@example.org"] and "storniert" in mail.body and order.number in mail.body
    assert send(lambda: services.cancel_order(order, by=users["turnen_head"])) == []


def test_created_by_manager(users, child, shirt, send):
    child.street, child.postal_code, child.city = "Musterweg 1", "12345", "Musterstadt"
    child.save()
    mails = send(lambda: services.create_for(child, [LineInput(shirt, 2)], by=users["turnen_head"]))
    (mail,) = mails
    assert mail.to == ["parent@example.org"] and "angelegt" in mail.body
    assert "2 × Shirt" in mail.body and "20,00 €" in mail.body


def test_new_round_reaches_members_of_the_department(users, turnen, shirt, send):
    round_ = OrderRound(department=turnen, name="Frühjahr", closes_at=timezone.now() + timedelta(days=7))
    mails = send(lambda: catalog.save_round(round_, [shirt.pk], by=users["turnen_head"]))
    assert to(mails) == ["parent@example.org", "trainer@example.org", "turnen-admin@example.org"]
    assert "Frühjahr" in mails[0].subject and "Abteilung Turnen" in mails[0].body
    assert f"shop:round:{round_.pk}:{users['parent'].pk}" in keys()
    round_.name = "Sommer"
    assert send(lambda: catalog.save_round(round_, [shirt.pk], by=users["turnen_head"])) == []


def test_new_club_round_reaches_club_members(users, send):
    badge = product(None, name="Aufnäher")
    round_ = OrderRound(department=None, name="Verein", closes_at=timezone.now() + timedelta(days=7))
    mails = send(lambda: catalog.save_round(round_, [badge.pk], by=users["club_head"]))
    assert "athletics-member@example.org" in to(mails) and "trainer@example.org" in to(mails)


def test_recipient_query_count(users, turnen):
    def count() -> int:
        with CaptureQueriesContext(connection) as queries:
            recipients_of(rights.members(turnen))
        return len(queries)

    small = count()
    for index in range(5):
        kid = f.member(turnen, first=f"Kind{index}")
        f.represent(users["parent"].person, kid)
        f.user_of(f.member(turnen, first=f"Mitglied{index}"))
    assert count() == small
