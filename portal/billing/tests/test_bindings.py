"""Verweise auf Abrechnungen und Sätze in ``events``: Veranstaltung löschen und Gast-Löschjob (Spec 5.7)."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from portal.billing import services
from portal.billing.models import Claim, ClaimStatus, HourlyRate
from portal.events import guests, trainers
from portal.events import services as event_services
from portal.events.models import Event
from portal.events.tests.factories import event_of
from portal.people.models import Person, RoleAssignment, RoleKind

from .conftest import add, billable, held, last_month, worked

pytestmark = pytest.mark.django_db


def test_event_with_claimed_participation_cannot_be_deleted(turnen, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    row = worked(held(event, month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, theo_user)
    # Zurückgegeben und Bestätigung zurückgenommen, danach (künstlich) wieder eingereicht: Ohne den Verweis zählte
    # nichts mehr als Anmeldung. Zeilen zurückgegebener Abrechnungen zählen nicht (Ruling R14,
    # ``test_final_fixes.py``).
    Claim.objects.filter(pk=claim.pk).update(status=ClaimStatus.RETURNED)
    trainers.unconfirm(row, theo_user)
    Claim.objects.filter(pk=claim.pk).update(status=ClaimStatus.SUBMITTED)
    assert event_services.has_registrations(event)
    with pytest.raises(ValidationError, match="sage die Termine ab"):
        event_services.delete_event(event, users["turnen_head"])
    assert Event.objects.filter(pk=event.pk).exists()


def test_guests_with_claim_or_rate_are_bound(turnen, users):
    def guest(first):
        person = Person.objects.create(first_name=first, last_name="Gast")
        RoleAssignment.objects.create(person=person, kind=RoleKind.GUEST, department=turnen)
        return person

    plain, with_claim, with_rate = guest("Gina"), guest("Gero"), guest("Gesa")
    Claim.objects.create(
        person=with_claim, department=turnen, month=last_month(), submitted_at=timezone.now(), total_amount=Decimal(0)
    )
    HourlyRate.objects.create(person=with_rate, function=billable(turnen), valid_from=date(2020, 1, 1), amount=10)
    assert guests._bound_ids([plain.pk, with_claim.pk, with_rate.pk]) == {with_claim.pk, with_rate.pk}
