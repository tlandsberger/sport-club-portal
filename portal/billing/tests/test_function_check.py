"""„Funktion nur mit Satz“ (Spec 5.1): Prüfung über ``events.trainers.register_function_check``."""

from datetime import time, timedelta

import pytest

from portal.billing import rates
from portal.events import schedules, services, trainers
from portal.events.models import Participation, ParticipationStatus, Schedule, ScheduleTrainer
from portal.events.tests.factories import event_of, function_of, occurrence, today

from .conftest import add, billable, make_trainer

pytestmark = pytest.mark.django_db


def missing_text(person, function, day):
    return (
        f"Für {person} gibt es am {day:%d.%m.%Y} keinen Stundensatz für „{function}“. "
        "Leiter tragen ihn unter „Stundensätze“ ein."
    )


def weekly_schedule(event, weeks=3):
    start = today() + timedelta(days=1)
    return Schedule.objects.create(
        event=event,
        weekday=start.weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=start,
        valid_until=start + timedelta(weeks=weeks),
    )


def test_function_without_rate_not_offered(turnen, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    event = event_of(turnen)
    function, helper = billable(turnen), function_of(turnen, name="Betreuer")
    day = today() + timedelta(days=7)
    upcoming = occurrence(event, day=day)

    assert trainers.function_unavailable(theo, function, event) == missing_text(theo, function, today())
    assert trainers.function_unavailable(theo, function, event, day) == missing_text(theo, function, day)
    assert trainers.function_unavailable(theo, helper, event) is None
    upcoming.event = event
    assert trainers.section(theo_user, upcoming).own_functions == [helper]
    with pytest.raises(trainers.TrainerError, match="Stundensätze"):
        trainers.set_function(upcoming, theo, function, theo_user)

    add(theo, function, today(), by=users["club_head"])
    assert trainers.function_unavailable(theo, function, event) is None
    assert trainers.section(theo_user, upcoming).own_functions == [function, helper]
    row = trainers.set_function(upcoming, theo, function, theo_user)
    assert row.function == function


def test_function_check_uses_occurrence_day(turnen, users):
    theo, head = users["trainer"].person, users["turnen_head"]
    event = event_of(turnen)
    function = billable(turnen)
    add(theo, function, today() + timedelta(days=1), by=users["club_head"])
    now = occurrence(event, day=today())
    later = occurrence(event, day=today() + timedelta(days=2))

    assert trainers.function_unavailable(theo, function, event, today()) == missing_text(theo, function, today())
    assert trainers.function_unavailable(theo, function, event, today() + timedelta(days=2)) is None
    with pytest.raises(trainers.TrainerError, match="Stundensätze"):
        trainers.set_function(now, theo, function, head)
    assert trainers.set_function(later, theo, function, head).status == ParticipationStatus.REGISTERED
    # Feste Einteilung und neue Veranstaltungen prüfen mit heute.
    with pytest.raises(trainers.TrainerError, match="Stundensätze"):
        trainers.save_schedule_trainer(weekly_schedule(event), theo, function, head)


def test_transfer_needs_rate_of_new_person(turnen, users):
    theo, head = users["trainer"].person, users["turnen_head"]
    ole = head.person
    make_trainer(ole, turnen)
    function = billable(turnen)
    add(theo, function, by=users["club_head"])
    row = trainers.set_function(occurrence(event_of(turnen)), theo, function, head)
    with pytest.raises(trainers.TrainerError, match="Stundensätze"):
        trainers.hand_over(row, ole, head)


def test_schedule_generation_skips_trainer_without_rate(turnen, users):
    theo = users["trainer"].person
    event = event_of(turnen)
    function = billable(turnen)
    schedule = weekly_schedule(event)
    # Feste Einteilung aus der Zeit vor dem Satz (direkt angelegt, der Service lehnt sie ab).
    ScheduleTrainer.objects.create(schedule=schedule, person=theo, function=function)
    schedules.generate(schedule)
    created = list(schedule.occurrences.all())
    assert created
    assert not Participation.objects.filter(person=theo).exists()
    assert all(item.trainer_missing_since is not None for item in created)

    # Mit Satz (ab heute) steht er an den neuen Terminen eines weiteren Zeitplans.
    add(theo, function, today(), by=users["club_head"])
    other = weekly_schedule(event_of(turnen, title="Kurs"))
    ScheduleTrainer.objects.create(schedule=other, person=theo, function=function)
    schedules.generate(other)
    created = list(other.occurrences.all())
    assert Participation.objects.filter(person=theo, occurrence__in=created).count() == len(created) > 0
    assert all(item.trainer_missing_since is None for item in created)


def test_existing_assignment_stays_after_rate_deleted(turnen, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    event = event_of(turnen)
    function = billable(turnen)
    rate = add(theo, function, by=users["club_head"])
    upcoming = occurrence(event)
    row = trainers.set_function(upcoming, theo, function, users["turnen_head"])
    rates.delete_rate(rate, users["club_head"])
    row.refresh_from_db()
    assert row.status == ParticipationStatus.REGISTERED and row.function == function
    upcoming.event = event
    assert [item.person for item in trainers.section(theo_user, upcoming).rows] == [theo]


def test_export_person_lists_rates(turnen, users):
    from datetime import date

    theo, function = users["trainer"].person, billable(turnen)
    club_function = billable(None, name="Helfer")
    make_trainer(theo, None)
    add(theo, function, date(2026, 3, 1), "15.00", users["club_head"])
    add(theo, club_function, date(2026, 2, 1), "12.50", users["club_head"])
    data = services.export_person(theo)
    assert data["Stundensätze"] == [
        {"Funktion": "Helfer", "Veranstalter": "Verein", "Gültig ab": "2026-02-01", "Betrag": "12.50"},
        {"Funktion": "Trainer", "Veranstalter": "Abteilung Turnen", "Gültig ab": "2026-03-01", "Betrag": "15.00"},
    ]
    assert services.export_person(users["parent"].person)["Stundensätze"] == []


def test_schedule_generation_checks_rate_per_occurrence_day(turnen, users):
    theo = users["trainer"].person
    event = event_of(turnen)
    function = billable(turnen)
    following = (today().replace(day=1) + timedelta(days=32)).replace(day=1)
    add(theo, function, following, by=users["club_head"])
    schedule = weekly_schedule(event, weeks=8)
    ScheduleTrainer.objects.create(schedule=schedule, person=theo, function=function)
    schedules.generate(schedule)
    created = list(schedule.occurrences.order_by("starts_at"))
    before = [item for item in created if item.scheduled_on < following]
    after = [item for item in created if item.scheduled_on >= following]
    assert before and after
    assigned = set(Participation.objects.filter(person=theo, function=function).values_list("occurrence_id", flat=True))
    assert assigned == {item.pk for item in after}
    assert all(item.trainer_missing_since is not None for item in before if not item.is_cancelled)
    assert all(item.trainer_missing_since is None for item in after)


def test_function_with_rates_cannot_be_deleted(turnen, users, monkeypatch):
    from portal.events.models import EventFunction

    function = billable(turnen)
    add(users["trainer"].person, function, by=users["club_head"])
    assert services.function_usage(function) == 1
    assert services.usage_map(EventFunction, EventFunction.objects.filter(pk=function.pk)) == {function.pk: 1}
    with pytest.raises(services.InUseError):
        services.delete_entry(function, actor=users["club_admin"])
    # Sicherheitsnetz ohne angemeldete Verwendung: ProtectedError wird zu InUseError.
    monkeypatch.setattr(services, "_function_usages", [])
    assert services.function_usage(function) == 0
    with pytest.raises(services.InUseError):
        services.delete_entry(function, actor=users["club_admin"])
    assert EventFunction.objects.filter(pk=function.pk).exists()
    from django.urls import reverse

    from portal.events.tests.factories import client_of

    monkeypatch.undo()
    url = reverse("event_function_delete", args=[str(turnen.pk), function.pk])
    response = client_of(users["club_admin"]).post(url, {"confirmed": "1"})
    assert response.status_code == 302 and EventFunction.objects.filter(pk=function.pk).exists()
