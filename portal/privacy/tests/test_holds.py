"""Löschsperren für Abrechnungen (Spec 5.3) und offene Bestellungen im Shop sowie Fremdschlüssel der Abrechnung auf
die Person."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from portal.billing.models import Claim, ClaimLine, ClaimStatus, HourlyRate
from portal.events.models import EventFunction
from portal.events.tests.factories import member
from portal.privacy import holds
from portal.privacy.holds import Hold
from portal.shop.models import Order, Shipment
from portal.shop.tests import factories as shop_factories

TODAY = date(2026, 12, 24)


@pytest.fixture(autouse=True)
def _registered_holds():
    saved = holds.snapshot()
    yield
    holds.restore(saved)


def claim(person, status, decided_at=None, month=date(2026, 2, 1)) -> Claim:
    return Claim.objects.create(
        person=person,
        month=month,
        status=status,
        submitted_at=datetime(2026, 3, 2, 10, tzinfo=UTC),
        decided_at=decided_at,
    )


def test_hold_submitted_claim(turnen):
    person = member(turnen)
    claim(person, ClaimStatus.SUBMITTED)
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC), month=date(2026, 1, 1))

    hold = holds.hold_of(person, date(2030, 1, 1))

    assert hold == Hold(until=None, text="wartet auf Freigabe einer Abrechnung")
    assert holds.holds([person.pk], date(2030, 1, 1)) == {person.pk: hold}


def test_hold_until_end_of_following_month(turnen):
    """Abrechnung am 15.03. freigegeben: Sperre bis einschließlich 30.04., Löschung erst ab 01.05."""
    person = member(turnen)
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC))

    assert holds.hold_of(person, date(2026, 4, 30)) == Hold(
        until=date(2026, 4, 30), text="wartet bis 30.04.2026 (Abrechnung)"
    )
    assert holds.hold_of(person, date(2026, 5, 1)) is None
    assert holds.holds([person.pk], date(2026, 5, 1)) == {}


def test_hold_uses_local_date_and_latest_approval(turnen):
    person = member(turnen)
    # 31.03. 22:30 UTC ist der 01.04. Ortszeit: Sperre bis Ende Mai.
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 31, 22, 30, tzinfo=UTC))
    claim(person, ClaimStatus.APPROVED, datetime(2026, 1, 10, 10, tzinfo=UTC), month=date(2025, 12, 1))

    assert holds.hold_of(person, date(2026, 5, 31)).until == date(2026, 5, 31)
    # Dezember freigegeben: bis Ende Januar des Folgejahres.
    other = member(turnen, first="Ole")
    claim(other, ClaimStatus.APPROVED, datetime(2026, 12, 10, 10, tzinfo=UTC))
    assert holds.hold_of(other, date(2027, 1, 31)).until == date(2027, 1, 31)


def test_returned_claim_does_not_hold(turnen):
    person = member(turnen)
    claim(person, ClaimStatus.RETURNED, datetime(2026, 3, 15, 10, tzinfo=UTC))

    assert holds.hold_of(person, date(2026, 3, 16)) is None


def test_registered_hold_combines(turnen):
    person = member(turnen)
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC))

    def later(person_ids, today):
        return {pk: Hold(until=date(2026, 6, 30), text="wartet bis 30.06.2026 (Test)") for pk in person_ids}

    holds.register_hold(later)
    holds.register_hold(later)

    assert holds.hold_of(person, date(2026, 4, 1)).until == date(2026, 6, 30)


def test_billing_cascade(turnen):
    person = member(turnen)
    function = EventFunction.objects.create(department=turnen, name="Trainer", is_billable=True)
    HourlyRate.objects.create(person=person, function=function, valid_from=date(2026, 1, 1), amount=Decimal("15"))
    returned = claim(person, ClaimStatus.RETURNED)
    ClaimLine.objects.create(
        claim=returned,
        starts_at=datetime(2026, 2, 2, 17, tzinfo=UTC),
        ends_at=datetime(2026, 2, 2, 18, tzinfo=UTC),
        event_title="Training",
        function_name="Trainer",
        minutes=60,
        rate=Decimal("15"),
        amount=Decimal("15"),
    )

    person.delete()

    assert not Claim.objects.exists()
    assert not ClaimLine.objects.exists()
    assert not HourlyRate.objects.exists()


# Bestellungen im Shop


def shop_order(person, *, single=False, **fields):
    shirt = shop_factories.product(None, partner="Sporthaus Beispiel", single_order_allowed=single)
    round_ = None if single else shop_factories.order_round(None, shirt)
    order = shop_factories.make_order(shirt, person, round_)
    if fields:
        Order.objects.filter(pk=order.pk).update(**fields)
    return order


def closed(order):
    now = timezone.now()
    Order.objects.filter(pk=order.pk).update(confirmed_at=now, confirmed_total=Decimal("40"), paid_at=now)
    order.shipments.update(ordered_at=now, delivered_at=now, handed_out_at=None if order.round_id is None else now)
    return order


OPEN_ORDER = Hold(until=None, text="wartet (offene Bestellung)")


def test_open_order_holds_deletion(turnen):
    """Vorläufig, zu bezahlen und bezahlt, aber nicht ausgegeben bzw. verschickt, halten die Löschung auf."""
    now = timezone.now()
    provisional = member(turnen, first="Ada")
    shop_order(provisional)
    unpaid = member(turnen, first="Ben")
    shop_order(unpaid, confirmed_at=now, confirmed_total=Decimal("40"))
    paid = member(turnen, first="Cem")
    order = shop_order(paid, confirmed_at=now, confirmed_total=Decimal("40"), paid_at=now)
    order.shipments.update(ordered_at=now, delivered_at=now)  # geliefert, aber noch nicht ausgegeben
    shipped_unpaid = member(turnen, first="Dana")
    single = shop_order(shipped_unpaid, single=True, confirmed_at=now, confirmed_total=Decimal("40"))
    single.shipments.update(ordered_at=now, delivered_at=now)
    ids = [provisional.pk, unpaid.pk, paid.pk, shipped_unpaid.pk]

    assert holds.shop_holds(ids, date(2030, 1, 1)) == dict.fromkeys(ids, OPEN_ORDER)
    assert holds.hold_of(provisional, date(2030, 1, 1)) == OPEN_ORDER


def test_closed_order_no_hold(turnen):
    collective = member(turnen, first="Ada")
    closed(shop_order(collective))
    single = member(turnen, first="Ben")
    closed(shop_order(single, single=True))
    mixed = member(turnen, first="Cem")
    closed(shop_order(mixed))
    shop_order(mixed)
    # Zwei Partner-Shops: einer ausgegeben, einer noch nicht – nicht abgeschlossen.
    partial = member(turnen, first="Dana")
    order = closed(shop_order(partial))
    Shipment.objects.create(order=order, partner="Taschenladen")

    found = holds.shop_holds([collective.pk, single.pk, mixed.pk, partial.pk], TODAY)

    assert found == {mixed.pk: OPEN_ORDER, partial.pk: OPEN_ORDER}


def test_cancelled_order_no_hold(turnen):
    person = member(turnen)
    shop_order(person, cancelled_at=timezone.now())
    shop_order(person, single=True, cancelled_at=timezone.now(), confirmed_at=timezone.now())

    assert holds.shop_holds([person.pk], TODAY) == {}
    assert holds.hold_of(person, TODAY) is None


def test_shop_hold_registered_and_combines_with_billing(turnen):
    person = member(turnen)
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC))
    shop_order(person)

    assert holds.shop_holds in holds.snapshot()
    assert holds.hold_of(person, date(2026, 4, 1)) == OPEN_ORDER


def test_shop_holds_query_count(turnen, django_assert_num_queries):
    people = [member(turnen, first=f"Kind{number}") for number in range(4)]
    for person in people:
        shop_order(person)
        closed(shop_order(person))

    with django_assert_num_queries(1):
        found = holds.shop_holds([person.pk for person in people], TODAY)

    assert len(found) == 4


# SEPA-Mandate (Mitgliedschaft)


def mandate(person, ended_on=None, reference="M-2026-00001"):
    from portal.membership.models import Mandate, MandateKind

    found = Mandate(
        person=person, reference=reference, granted_on=date(2024, 1, 1), kind=MandateKind.PAPER, ended_on=ended_on
    )
    found.set_bank("Mia Muster", "DE89370400440532013000")
    found.save()
    return found


def test_hold_running_mandate_without_end(turnen):
    person = member(turnen)
    mandate(person)

    assert holds.mandate_holds([person.pk], date(2040, 1, 1)) == {
        person.pk: Hold(until=None, text="wartet (laufendes SEPA-Mandat)")
    }


def test_hold_ended_mandate_fourteen_months(turnen):
    """Mandat endet am 31.03.2026: Sperre bis einschließlich 31.05.2027, danach frei."""
    person = member(turnen, left=date(2026, 3, 31))
    mandate(person, ended_on=date(2026, 3, 31))
    mandate(person, ended_on=date(2025, 1, 31), reference="M-2025-00001")

    expected = Hold(until=date(2027, 5, 31), text="wartet (SEPA-Mandat bis 31.05.2027)")
    assert holds.mandate_holds([person.pk], date(2027, 5, 31)) == {person.pk: expected}
    assert holds.mandate_holds([person.pk], date(2027, 6, 1)) == {}


def test_mandate_hold_registered_and_combined(turnen):
    """``privacy`` meldet die Sperre in ``ready`` an; die längste Sperre gilt."""
    assert holds.mandate_holds in holds.snapshot()
    person = member(turnen)
    mandate(person, ended_on=date(2026, 3, 31))
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC))

    assert holds.hold_of(person, date(2026, 4, 1)) == Hold(
        until=date(2027, 5, 31), text="wartet (SEPA-Mandat bis 31.05.2027)"
    )


def test_mandate_hold_query_count(turnen, django_assert_num_queries):
    people = [member(turnen, first=f"P{index}") for index in range(3)]
    for index, person in enumerate(people):
        mandate(person, reference=f"M-2026-{index:05d}")
        mandate(person, ended_on=date(2026, 1, 31), reference=f"M-2025-{index:05d}")

    with django_assert_num_queries(1):
        result = holds.mandate_holds([person.pk for person in people], date(2026, 6, 1))

    assert len(result) == 3
