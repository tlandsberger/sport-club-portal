"""Wer gefragt wird (Spec 5.2) und Ende der Tätigkeit (Spec 5.7)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.compliance import audience, rights
from portal.compliance.models import TrainerActivity
from portal.events import services as event_services
from portal.events.models import (
    EventFunction,
    Participation,
    ParticipationStatus,
    Schedule,
    ScheduleTrainer,
    Weekday,
)
from portal.events.tests import factories as f
from portal.people.models import Person, RoleAssignment, RoleKind

pytestmark = pytest.mark.django_db


def function_of(department=None) -> EventFunction:
    return EventFunction.objects.get_or_create(department=department, name="Riegenführung")[0]


def take(person, department=None, *, day: date, status=ParticipationStatus.REGISTERED, cancelled=False, function=True):
    occurrence = f.occurrence(f.event_of(department), day=day)
    if cancelled:
        occurrence.cancelled_at = timezone.now()
        occurrence.save(update_fields=["cancelled_at"])
    Participation.objects.create(
        occurrence=occurrence, person=person, status=status, function=function_of(department) if function else None
    )


def schedule(person, department=None, *, valid_from: date, valid_until: date | None = None):
    row = Schedule.objects.create(
        event=f.event_of(department),
        weekday=Weekday.values[0],
        start_time="18:00",
        end_time="19:00",
        valid_from=valid_from,
        valid_until=valid_until,
    )
    ScheduleTrainer.objects.create(schedule=row, person=person, function=function_of(department))


def year_ago() -> date:
    today = f.today()
    return today.replace(year=today.year - 1, day=min(today.day, 28) if today.month == 2 else today.day)


def test_trainer_by_role(turnen, athletics):
    person = f.member(turnen)
    f.role(person, RoleKind.TRAINER, turnen)
    assert audience.trainer_ids(turnen, f.today()) == {person.pk}
    assert audience.trainer_ids(athletics, f.today()) == set()
    assert audience.trainer_ids(None, f.today()) == {person.pk}


def test_role_in_inactive_department_does_not_count(turnen):
    person = f.member(turnen)
    f.role(person, RoleKind.TRAINER, turnen)
    turnen.is_active = False
    turnen.save()
    assert audience.trainer_ids(None, f.today()) == set()


def test_trainer_by_function_last_12_months(turnen, athletics):
    inside, outside, cancelled, waiting, plain, later = [f.member(turnen) for _ in range(6)]
    take(inside, turnen, day=year_ago())
    take(outside, turnen, day=year_ago() - timedelta(days=1))
    take(cancelled, turnen, day=f.today() - timedelta(days=3), cancelled=True)
    take(waiting, turnen, day=f.today() - timedelta(days=3), status=ParticipationStatus.WAITLIST)
    take(plain, turnen, day=f.today() - timedelta(days=3), function=False)
    take(later, turnen, day=f.today() + timedelta(days=3))
    assert audience.trainer_ids(turnen, f.today()) == {inside.pk}
    assert audience.trainer_ids(athletics, f.today()) == set()
    assert audience.trainer_ids(None, f.today()) == {inside.pk}


def test_twelve_months_from_leap_day(turnen):
    person = f.member(turnen)
    take(person, turnen, day=date(2023, 2, 28))
    assert audience.trainer_ids(turnen, date(2024, 2, 29)) == {person.pk}
    assert audience.trainer_ids(turnen, date(2024, 3, 1)) == set()


def test_trainer_by_fixed_schedule(turnen):
    running, ending, over, future = [f.member(turnen) for _ in range(4)]
    today = f.today()
    schedule(running, turnen, valid_from=today - timedelta(days=100))
    schedule(ending, turnen, valid_from=today, valid_until=today)
    schedule(over, turnen, valid_from=today - timedelta(days=100), valid_until=today - timedelta(days=1))
    schedule(future, turnen, valid_from=today + timedelta(days=1))
    assert audience.trainer_ids(turnen, today) == {running.pk, ending.pk}


def test_club_template_any_organizer(turnen, athletics):
    club_role, department_role, club_function, fixed = [f.member() for _ in range(4)]
    f.role(club_role, RoleKind.TRAINER)
    f.role(department_role, RoleKind.TRAINER, athletics)
    take(club_function, None, day=f.today() - timedelta(days=1))
    schedule(fixed, turnen, valid_from=f.today())
    everyone = {club_role.pk, department_role.pk, club_function.pk, fixed.pk}
    assert audience.trainer_ids(None, f.today()) == everyone
    assert audience.trainer_ids(turnen, f.today()) == {fixed.pk}


@pytest.mark.parametrize("way", ["function", "schedule"])
def test_inactive_department_does_not_count(turnen, way):
    person = f.member(turnen)
    user = f.user_of(person)
    if way == "function":
        take(person, turnen, day=f.today() - timedelta(days=1))
    else:
        schedule(person, turnen, valid_from=f.today())
    turnen.is_active = False
    turnen.save()
    assert audience.trainer_ids(None, f.today()) == set()
    assert audience.trainer_ids(turnen, f.today()) == set()
    assert not rights.sees_organizer(user, None)
    audience.record_activity()
    assert not TrainerActivity.objects.exists()


def test_activity_end_after_role_removed(turnen):
    person = f.member(turnen)
    f.role(person, RoleKind.TRAINER, turnen)
    first = f.today() - timedelta(days=10)
    audience.record_activity(first)
    audience.record_activity(first + timedelta(days=1))
    assert audience.activity_end(person.pk) is None
    RoleAssignment.objects.all().delete()
    audience.record_activity(first + timedelta(days=2))
    assert audience.activity_end(person.pk) == first + timedelta(days=1)
    assert TrainerActivity.objects.count() == 1


def test_activity_end_unknown_without_record(turnen):
    assert audience.activity_end(f.member(turnen).pk) is None


def test_activity_deleted_with_person(turnen):
    person = f.member(turnen)
    f.role(person, RoleKind.TRAINER, turnen)
    audience.record_activity()
    Person.objects.filter(pk=person.pk).delete()
    assert not TrainerActivity.objects.exists()


def test_record_activity_is_daily_job():
    from portal.core import scheduler

    assert audience.record_activity in scheduler._daily


def test_export_contains_last_active_day(turnen):
    person = f.member(turnen)
    part = event_services.export_person(person)["Erklärungen und Nachweise"]
    assert part == {"Zuletzt Übungsleiter am": None}
    f.role(person, RoleKind.TRAINER, turnen)
    audience.record_activity(date(2026, 3, 5))
    part = event_services.export_person(person)["Erklärungen und Nachweise"]
    assert part == {"Zuletzt Übungsleiter am": "2026-03-05"}


def test_trainer_by_function_sees_organizer(client, turnen, athletics):
    person = f.member(turnen)
    user = f.user_of(person)
    assert not rights.sees_organizer(user, turnen)
    take(person, turnen, day=f.today() - timedelta(days=1))
    assert rights.sees_organizer(user, turnen)
    assert rights.sees_organizer(user, None)
    assert not rights.sees_organizer(user, athletics)
    client.force_login(user)
    assert client.get(reverse("compliance_templates", args=[turnen.pk])).status_code == 403
    assert client.get(reverse("compliance_templates", args=[athletics.pk])).status_code == 404


def test_fixed_trainer_sees_organizer(client, turnen, athletics):
    person = f.member(turnen)
    user = f.user_of(person)
    schedule(person, turnen, valid_from=f.today())
    client.force_login(user)
    assert client.get(reverse("compliance_templates", args=[turnen.pk])).status_code == 403
    assert client.get(reverse("compliance_templates", args=[athletics.pk])).status_code == 404
