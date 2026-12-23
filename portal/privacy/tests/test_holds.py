"""Löschsperre für Abrechnungen (Spec 5.3) und Fremdschlüssel der Abrechnung auf die Person."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from portal.billing.models import Claim, ClaimLine, ClaimStatus, HourlyRate
from portal.events.models import EventFunction
from portal.events.tests.factories import member
from portal.privacy import holds
from portal.privacy.holds import Hold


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
