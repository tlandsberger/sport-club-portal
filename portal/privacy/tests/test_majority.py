"""Volljährigkeit (Spec 5.5): Vorankündigung an die Vertreter und Lösen der Vertretung am 18. Geburtstag."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from portal.core import scheduler
from portal.core.models import AuditEntry
from portal.events.tests.factories import member, represent, user_of
from portal.notifications.models import SentNotification
from portal.people.models import ClubMembership, Representation
from portal.privacy import jobs, majority
from portal.privacy.models import DeletionSchedule

pytestmark = pytest.mark.django_db


@pytest.fixture
def announce(django_capture_on_commit_callbacks):
    def run(today: date) -> int:
        with django_capture_on_commit_callbacks(execute=True):
            return majority.announce(today)

    return run


def family(birth: date, *departments):
    """Kind (Vereinsmitglied) mit einem Vertreter, der einen Benutzer hat."""
    child = member(*departments, first="Kim", birth=birth)
    parent = member(first="Paula")
    represent(parent, child)
    return child, parent, user_of(parent)


def test_announcement_month_before(announce):
    child, _parent, user = family(date(2008, 6, 15))

    assert announce(date(2026, 5, 14)) == 0
    assert announce(date(2026, 5, 15)) == 1

    record = SentNotification.objects.get()
    assert record.user == user
    assert record.key == f"privacy-majority-{child.pk}-2026:{user.pk}"
    assert record.title == "Kim wird bald volljährig"
    body = mail.outbox[0].body
    assert "Kim wird am 15.06. volljährig. Danach kannst du nicht mehr für Kim handeln." in body
    assert f"{reverse('people:my_data')}?person={child.pk}" in body


@pytest.mark.parametrize(
    ("birth", "first_day", "majority_text"),
    [
        (date(2008, 3, 31), date(2026, 2, 28), "31.03."),
        (date(2010, 3, 31), date(2028, 2, 29), "31.03."),
        # 29.02.: volljährig (wie ``is_adult``) am 01.03.
        (date(2008, 2, 29), date(2026, 2, 1), "01.03."),
    ],
)
def test_announcement_on_missing_calendar_day(announce, birth, first_day, majority_text):
    family(birth)

    assert announce(first_day - timedelta(days=1)) == 0
    assert announce(first_day) == 1
    assert f"Kim wird am {majority_text} volljährig." in mail.outbox[0].body


def test_announcement_is_caught_up_for_seven_days(announce):
    family(date(2008, 6, 15))

    assert announce(date(2026, 5, 23)) == 0
    assert announce(date(2026, 5, 22)) == 1


def test_announcement_once_per_year(announce):
    child, _parent, _user = family(date(2008, 6, 15))
    other = member(first="Pit")
    represent(other, child)
    user_of(other)

    assert announce(date(2026, 5, 15)) == 2
    assert announce(date(2026, 5, 16)) == 0
    assert SentNotification.objects.count() == 2


def test_announcement_without_recipient(announce):
    child = member(first="Kim", birth=date(2008, 6, 15))
    represent(member(first="Paula"), child)
    member(first="Ohne", birth=date(2008, 6, 15))

    assert announce(date(2026, 5, 15)) == 0


def test_announcement_mentions_invitation(announce, turnen, athletics):
    family(date(2008, 6, 15), turnen, athletics)

    announce(date(2026, 5, 15))

    body = mail.outbox[0].body
    assert "Kim kann einen eigenen Zugang bekommen; frag dafür die Abteilung" in body
    assert "die Abteilung Leichtathletik oder die Abteilung Turnen." in body


def test_announcement_mentions_club_without_department(announce):
    family(date(2008, 6, 15))

    announce(date(2026, 5, 15))

    assert "frag dafür den Verein." in mail.outbox[0].body


def test_announcement_without_invitation_hint_for_child_with_user(announce):
    child, _parent, user = family(date(2008, 6, 15))
    child_user = user_of(child)

    assert announce(date(2026, 5, 15)) == 1

    assert not SentNotification.objects.filter(user=child_user).exists()
    assert mail.outbox[0].to == [user.email]
    assert "eigenen Zugang" not in mail.outbox[0].body


def at(monkeypatch, moment: datetime) -> None:
    monkeypatch.setattr(timezone, "now", lambda: moment)


def test_representation_ends_on_birthday(monkeypatch):
    child, parent, _user = family(date(2008, 6, 15))

    at(monkeypatch, datetime(2026, 6, 14, 21, 30, tzinfo=UTC))  # 23:30 Ortszeit am Vortag
    jobs.daily()
    assert Representation.objects.filter(represented=child).exists()

    at(monkeypatch, datetime(2026, 6, 14, 22, 30, tzinfo=UTC))  # 00:30 Ortszeit am Geburtstag
    jobs.daily()

    assert not Representation.objects.exists()
    for person in (child, parent):
        entry = AuditEntry.objects.get(person_id=person.pk, action="representative_unlink")
        assert entry.summary.endswith("(automatisch: volljährig)")
        assert entry.actor_name == ""


def test_missed_days_are_caught_up():
    _child, _parent, _user = family(date(2008, 6, 15))
    minor = member(first="Lou", birth=date(2012, 1, 1))
    represent(member(first="Pit"), minor)

    assert majority.end_representations(date(2026, 9, 1)) == 1

    assert list(Representation.objects.values_list("represented", flat=True)) == [minor.pk]


def test_without_birth_date_nothing_ends(announce):
    child = member(first="Kim")
    parent = member(first="Paula")
    represent(parent, child)
    user_of(parent)

    assert announce(date(2026, 5, 15)) == 0
    assert majority.end_representations(date(2100, 1, 1)) == 0
    assert Representation.objects.count() == 1


def test_representative_marked_after_majority(monkeypatch):
    """Ausgetretenes Mitglied, nur noch Vertreter: vorgemerkt erst am 18. Geburtstag, mit voller Frist."""
    child, parent, _user = family(date(2008, 6, 15))
    ClubMembership.objects.filter(person=parent).update(left_on=date(2025, 1, 31))

    at(monkeypatch, datetime(2026, 6, 14, 1, 0, tzinfo=UTC))
    jobs.daily()
    assert not DeletionSchedule.objects.filter(person=parent).exists()

    at(monkeypatch, datetime(2026, 6, 15, 1, 0, tzinfo=UTC))
    jobs.daily()

    schedule = DeletionSchedule.objects.get(person=parent)
    assert schedule.unbound_since == date(2026, 6, 14)
    assert schedule.due_on == date(2026, 9, 14)
    assert not DeletionSchedule.objects.filter(person=child).exists()


def test_announcement_not_at_night(monkeypatch, django_capture_on_commit_callbacks):
    """eigener Job alle paar Minuten, nur zwischen 9 und 20 Uhr Ortszeit."""
    family(date(2008, 6, 15))
    assert majority.announce_job in scheduler._periodic

    def run(hour_utc: int) -> int:
        at(monkeypatch, datetime(2026, 5, 15, hour_utc, 0, tzinfo=UTC))  # Ortszeit: UTC + 2
        with django_capture_on_commit_callbacks(execute=True):
            jobs.daily()
            return majority.announce()

    assert run(0) == 0  # 02:00
    assert run(18) == 0  # 20:00
    assert not SentNotification.objects.exists()
    assert run(8) == 1  # 10:00
    assert run(9) == 0
    assert SentNotification.objects.count() == 1


def test_end_representations_continues_after_error(monkeypatch, caplog):
    import logging

    from portal.people import services as people

    first, _parent, _user = family(date(2008, 1, 1))
    second = member(first="Lou", birth=date(2008, 2, 1))
    represent(member(first="Pit"), second)
    original = people.unlink_representative

    def flaky(rep, **kwargs):
        if rep.represented_id == first.pk:
            raise RuntimeError("kaputt")
        return original(rep, **kwargs)

    monkeypatch.setattr(people, "unlink_representative", flaky)
    with caplog.at_level(logging.ERROR, logger="portal.privacy.majority"):
        assert majority.end_representations(date(2026, 9, 1)) == 1

    assert list(Representation.objects.values_list("represented", flat=True)) == [first.pk]
    assert "kaputt" in caplog.text


def test_daily_job_continues_after_error(monkeypatch, caplog):
    import logging

    from portal.privacy import deletion, lifecycle

    calls: list[str] = []

    def broken(name):
        def run(*args, **kwargs):
            calls.append(name)
            raise RuntimeError(name)

        return run

    monkeypatch.setattr(majority, "end_representations", broken("majority"))
    monkeypatch.setattr(lifecycle, "refresh", broken("refresh"))
    monkeypatch.setattr(deletion, "run", broken("run"))
    with caplog.at_level(logging.ERROR, logger="portal.privacy.jobs"):
        jobs.daily()

    assert calls == ["majority", "refresh", "run"]
    assert len([record for record in caplog.records if record.levelno == logging.ERROR]) == 3


@pytest.mark.parametrize(
    ("local", "expected"),
    [((8, 59, 59), 0), ((9, 0, 0), 1), ((19, 59, 59), 1), ((20, 0, 0), 0)],
)
def test_announcement_window_edges(monkeypatch, django_capture_on_commit_callbacks, local, expected):
    """von 9:00 bis vor 20:00 Ortszeit (im Mai UTC + 2)."""
    family(date(2008, 6, 15))
    hour, minute, second = local
    at(monkeypatch, datetime(2026, 5, 15, hour - 2, minute, second, tzinfo=UTC))

    with django_capture_on_commit_callbacks(execute=True):
        assert majority.announce() == expected
