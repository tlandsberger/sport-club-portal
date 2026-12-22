"""Sperre eingereichter Monate über ``events.locks.register_lock`` (Spec 5.2)."""

from datetime import date, time, timedelta

import pytest
from django.core.exceptions import ValidationError

from portal.billing import services
from portal.billing.models import Claim, ClaimStatus
from portal.events import schedules, trainers
from portal.events import services as event_services
from portal.events.models import Participation, ParticipationStatus
from portal.events.tests.factories import event_of, function_of, trainer

from .conftest import add, billable, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db

LOCKED = "Die Abrechnung für diesen Monat ist eingereicht. Zum Nachtragen muss sie zurückgegeben werden."


def test_lock_blocks_changes_and_new_assignment(turnen, users):
    theo_user, head = users["trainer"], users["turnen_head"]
    theo = theo_user.person
    function, helper = billable(turnen), function_of(turnen, name="Betreuer")
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    ole_user = trainer(turnen, first="Ole")
    add(ole_user.person, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    first = held(event, month.replace(day=3))
    row = worked(first, theo, function, 60)
    claim = services.submit(theo, turnen, month, theo_user)

    # Danach angelegt: ein weiterer Termin im selben Monat
    later = held(event, month.replace(day=20))
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.unconfirm(row, theo_user)
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.adjust_minutes(row, 30, theo_user)
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.set_function(later, theo, function, head)
    assert not Participation.objects.filter(occurrence=later, person=theo).exists()
    ole_row = worked(later, ole_user.person, function, None)
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.hand_over(ole_row, theo, head)
    unconfirmed = worked(held(event, month.replace(day=21)), theo, function, None)
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.confirm(unconfirmed, 60, theo_user)
    with pytest.raises(ValidationError, match="Zum Nachtragen"):
        event_services.update_occurrence(first, {"starts_at": first.starts_at + timedelta(minutes=30)}, head)

    # Unberührt: Teilnehmer ohne Funktion, nicht abrechnungsrelevante Funktionen, andere Personen
    assert services.lock_reason(Participation(occurrence=later, person=theo)) is None
    assert services.lock_reason(Participation(occurrence=later, person=theo, function=helper)) is None
    assert services.lock_reason(ole_row) is None
    trainers.set_function(later, theo, helper, head)

    # Zurückgegeben: wieder offen
    Claim.objects.filter(pk=claim.pk).update(status=ClaimStatus.RETURNED)
    trainers.adjust_minutes(row, 45, theo_user)
    trainers.unconfirm(row, theo_user)
    row.refresh_from_db()
    assert row.confirmed_at is None
    # Freigegeben sperrt wie eingereicht.
    Claim.objects.filter(pk=claim.pk).update(status=ClaimStatus.APPROVED)
    assert services.lock_reason(row) == LOCKED


def test_two_organizers_two_claims_separate_locks(turnen, athletics, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    make_trainer(theo, athletics)
    turnen_function, athletics_function = billable(turnen), billable(athletics, name="Trainer LA")
    add(theo, turnen_function, date(2020, 1, 1), by=users["club_head"])
    add(theo, athletics_function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    turnen_row = worked(held(event_of(turnen), month.replace(day=2)), theo, turnen_function, 60)
    athletics_row = worked(held(event_of(athletics), month.replace(day=2), minutes=120), theo, athletics_function, 120)
    views = services.months_for(theo)
    assert {(view.department, view.total_minutes) for view in views} == {(turnen, 60), (athletics, 120)}

    first = services.submit(theo, turnen, month, theo_user)
    assert services.lock_reason(turnen_row) == LOCKED
    assert services.lock_reason(athletics_row) is None
    trainers.adjust_minutes(athletics_row, 90, theo_user)
    second = services.submit(theo, athletics, month, theo_user)
    assert first.pk != second.pk and second.total_minutes == 90
    assert Claim.objects.filter(person=theo, month=month).count() == 2


def test_club_events_have_own_claim(users):
    """Vereinsveranstaltungen (Veranstalter leer) bilden eine eigene Abrechnung mit eigener Sperre."""
    theo_user = users["trainer"]
    theo = theo_user.person
    make_trainer(theo, None)
    function = billable(None, name="Helfer Verein")
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    row = worked(held(event_of(None), month.replace(day=2)), theo, function, 60)
    claim = services.submit(theo, None, month, theo_user)
    assert claim.department is None and services.lock_reason(row) == LOCKED
    with pytest.raises(services.BillingError, match="schon eingereicht"):
        services.submit(theo, None, month, theo_user)


@pytest.fixture
def submitted(turnen, users):
    """Theo hat den Vormonat bei Turnen eingereicht (ein Einsatz am 3.)."""
    theo_user = users["trainer"]
    theo = theo_user.person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    row = worked(held(event, month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, theo_user)
    return {"theo": theo, "function": function, "month": month, "event": event, "row": row, "claim": claim}


def test_lock_by_claim_line_even_if_no_longer_billable(submitted, users):
    function, row = submitted["function"], submitted["row"]
    function.is_billable = False
    function.save()
    row.refresh_from_db()
    assert services.lock_reason(row) == LOCKED
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.unconfirm(row, users["trainer"])


def test_cancelled_row_does_not_block_other_assignment(submitted, turnen, users):
    theo, month = submitted["theo"], submitted["month"]
    later = held(submitted["event"], month.replace(day=20))
    cancelled = worked(later, theo, submitted["function"], None, status=ParticipationStatus.CANCELLED)
    assert services.lock_reason(cancelled) is None
    helper = function_of(turnen, name="Betreuer")
    row = trainers.set_function(later, theo, helper, users["turnen_head"])
    assert row.pk == cancelled.pk and row.function == helper
    # Wieder mit der abrechnungsrelevanten Funktion: gesperrt
    other = held(submitted["event"], month.replace(day=21))
    worked(other, theo, submitted["function"], None, status=ParticipationStatus.CANCELLED)
    with pytest.raises(trainers.TrainerError, match=LOCKED):
        trainers.set_function(other, theo, submitted["function"], users["turnen_head"])


def test_moving_occurrence_into_locked_month_blocked(submitted, users):
    theo, month, head = submitted["theo"], submitted["month"], users["turnen_head"]
    earlier = (month - timedelta(days=1)).replace(day=1)
    occurrence = held(submitted["event"], earlier.replace(day=10))
    worked(occurrence, theo, submitted["function"], None)
    target = schedules.local_datetime(month.replace(day=10), time(18))
    with pytest.raises(ValidationError, match="Zum Nachtragen"):
        event_services.update_occurrence(
            occurrence, {"starts_at": target, "ends_at": target + timedelta(hours=1)}, head
        )
    occurrence.refresh_from_db()
    assert services.month_of(occurrence) == earlier
    # Innerhalb des offenen Monats verschieben geht.
    inside = schedules.local_datetime(earlier.replace(day=11), time(18))
    event_services.update_occurrence(occurrence, {"starts_at": inside, "ends_at": inside + timedelta(hours=1)}, head)
