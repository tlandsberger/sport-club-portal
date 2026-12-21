"""Zeitpläne: Rhythmus, Erzeugen der Termine, Horizont und Neu-Erzeugen."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from portal.events import schedules, services
from portal.events.models import Event, Occurrence, Schedule

BERLIN = ZoneInfo("Europe/Berlin")
pytestmark = pytest.mark.django_db


def make_schedule(department=None, **kwargs):
    event = Event.objects.create(department=department, title="Training", location="Halle")
    values = {
        "weekday": 0,
        "start_time": time(18),
        "end_time": time(19),
        "valid_from": date(2026, 1, 1),
        **kwargs,
    }
    return Schedule.objects.create(event=event, **values)


def local(occurrence):
    return occurrence.starts_at.astimezone(BERLIN)


def test_schedule_dates_weekly_interval():
    schedule = make_schedule(interval=2, valid_from=date(2026, 1, 7))  # Mittwoch, erster Montag: 12.01.
    days = list(schedules.schedule_dates(schedule, date(2026, 1, 1), date(2026, 3, 1)))
    assert days == [date(2026, 1, 12), date(2026, 1, 26), date(2026, 2, 9), date(2026, 2, 23)]
    later = list(schedules.schedule_dates(schedule, date(2026, 2, 1), date(2026, 3, 1)))
    assert later == [date(2026, 2, 9), date(2026, 2, 23)]
    assert schedules.on_schedule(schedule, date(2026, 1, 12))
    assert not schedules.on_schedule(schedule, date(2026, 1, 19))
    assert not schedules.on_schedule(schedule, date(2025, 12, 29))


def test_schedule_dates_nth_and_last_weekday():
    saturday = make_schedule(repeat="month", week_of_month=1, weekday=5)
    assert list(schedules.schedule_dates(saturday, date(2026, 1, 1), date(2026, 3, 31))) == [
        date(2026, 1, 3),
        date(2026, 2, 7),
        date(2026, 3, 7),
    ]
    friday = make_schedule(repeat="month", week_of_month=-1, weekday=4, valid_until=date(2026, 2, 27))
    assert list(schedules.schedule_dates(friday, date(2026, 1, 1), date(2026, 12, 31))) == [
        date(2026, 1, 30),
        date(2026, 2, 27),
    ]


def test_generate_respects_dst():
    schedule = make_schedule(weekday=6, start_time=time(10), end_time=time(11))
    schedules.generate(schedule, today=date(2026, 1, 1))
    by_day = {local(o).date(): o for o in Occurrence.objects.all()}
    for day in (date(2026, 3, 22), date(2026, 3, 29), date(2026, 10, 18), date(2026, 10, 25)):
        assert local(by_day[day]).time() == time(10)
        assert by_day[day].ends_at.astimezone(BERLIN).time() == time(11)


def test_generate_sets_registration_window_and_is_idempotent():
    schedule = make_schedule(weekday=6, opens_hours_before=48, closes_hours_before=2, valid_until=date(2026, 4, 5))
    assert schedules.generate(schedule, today=date(2026, 3, 29)) == 2
    assert schedules.generate(schedule, today=date(2026, 3, 29)) == 0
    first = Occurrence.objects.order_by("starts_at").first()
    assert first.starts_at - first.registration_opens_at == timedelta(hours=48)
    assert first.starts_at - first.registration_closes_at == timedelta(hours=2)
    assert first.location == "" and first.place == "Halle"


def test_horizon_twelve_months():
    schedule = make_schedule()
    today = date(2026, 1, 1)
    schedules.generate(schedule, today=today)
    days = [local(o).date() for o in Occurrence.objects.all()]
    assert min(days) == date(2026, 1, 5)
    assert max(days) == date(2026, 12, 28)
    assert schedule.generated_until == date(2027, 1, 1)
    assert schedules.horizon(date(2028, 2, 29)) == date(2029, 2, 28)


def test_ensure_generated_rolls(athletics):
    schedule = make_schedule()
    inactive = make_schedule(department=athletics)
    athletics.is_active = False
    athletics.save()
    schedules.ensure_generated(today=date(2026, 1, 1))
    count = schedule.occurrences.count()
    schedules.ensure_generated(today=date(2026, 3, 1))
    assert schedule.occurrences.count() > count
    assert max(local(o).date() for o in schedule.occurrences.all()) == date(2027, 3, 1)
    assert not inactive.occurrences.exists()


def future_schedule(**kwargs):
    today = timezone.localdate()
    values = {"weekday": (today + timedelta(days=1)).weekday(), "valid_from": today, **kwargs}
    values.setdefault("valid_until", today + timedelta(weeks=8))
    schedule = make_schedule(**values)
    schedules.generate(schedule)
    return schedule


def test_regenerate_keeps_touched(monkeypatch):
    schedule = future_schedule()
    first, moved, extended, plain = list(schedule.occurrences.order_by("starts_at"))[:4]
    services.cancel(first, None)
    later = {"starts_at": moved.starts_at + timedelta(days=1), "ends_at": moved.ends_at + timedelta(days=1)}
    services.update_occurrence(moved, later, None)
    original = schedules.is_touched
    monkeypatch.setattr(schedules, "is_touched", lambda o: o.pk == extended.pk or original(o))
    schedule.start_time = time(17)
    schedule.save()

    kept = schedules.regenerate(schedule)

    assert {o.pk for o in kept} == {first.pk, moved.pk, extended.pk}
    assert not Occurrence.objects.filter(pk=plain.pk).exists()
    rest = schedule.occurrences.exclude(pk__in=[o.pk for o in kept])
    assert rest.exists() and all(local(o).time() == time(17) for o in rest)
    # Für die behaltenen Termine entsteht kein zweiter, auch nicht für den verschobenen.
    days = [o.scheduled_on for o in schedule.occurrences.all()]
    assert len(days) == len(set(days))


def test_regenerate_keeps_past_occurrences():
    today = timezone.localdate()
    schedule = make_schedule(valid_from=today - timedelta(weeks=4), valid_until=today + timedelta(weeks=4))
    schedules.generate(schedule, today=today - timedelta(weeks=4))
    past = schedule.occurrences.filter(starts_at__lt=timezone.now()).count()
    assert past
    assert schedules.regenerate(schedule) == []
    assert schedule.occurrences.filter(starts_at__lt=timezone.now()).count() == past


def test_generate_skips_todays_past_start(monkeypatch):
    monday = date(2026, 6, 1)
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 6, 1, 20, tzinfo=BERLIN))
    schedule = make_schedule()
    schedules.generate(schedule)
    assert local(schedule.occurrences.order_by("starts_at").first()).date() == monday + timedelta(weeks=1)


def test_generate_keeps_todays_later_start(monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 6, 1, 17, tzinfo=BERLIN))
    schedule = make_schedule()
    schedules.generate(schedule)
    assert local(schedule.occurrences.order_by("starts_at").first()).date() == date(2026, 6, 1)


def test_own_trainers_count_is_touched():
    schedule = future_schedule()
    occurrence = schedule.occurrences.first()
    assert not schedules.is_touched(occurrence)
    occurrence.trainers_count = False
    assert schedules.is_touched(occurrence)
