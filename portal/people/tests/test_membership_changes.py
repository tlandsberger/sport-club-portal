"""Hook ``register_membership_change`` und Protokoll beim Wiedereintritt."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people import services
from portal.people.models import ClubMembership, DepartmentMembership

pytestmark = pytest.mark.django_db


@pytest.fixture
def seen():
    saved = services.snapshot_membership_changes()
    calls: list[tuple] = []
    services.restore_membership_changes([])

    def record(membership, old_left_on, new_left_on, by, *, kind):
        calls.append((type(membership), kind, old_left_on, new_left_on, by))

    services.register_membership_change(record)
    services.register_membership_change(record)  # doppelt zählt einmal
    yield calls
    services.restore_membership_changes(saved)


def test_every_change_calls_the_hook_once(person, turnen, seen):
    today = timezone.localdate()
    first, second, third = (today + timedelta(days=n) for n in (10, 20, 30))
    services.join_club(person, date(2020, 1, 1), None)
    services.join_department(person, turnen, date(2020, 1, 1), None)
    period = DepartmentMembership.objects.get(person=person)
    services.leave_department(period, first, None)
    services.change_left_on(period, second, None)
    services.change_left_on(period, second, None)  # unverändert: kein Aufruf
    services.undo_leave(period, None)
    services.leave_club(person, third, None)  # beendet die Abteilung mit, ein Aufruf
    club = ClubMembership.objects.get(person=person)
    services.change_left_on(club, second, None)
    services.undo_leave(club, None)

    club_type, department = ClubMembership, DepartmentMembership
    assert seen == [
        (club_type, "join", None, None, None),
        (department, "join", None, None, None),
        (department, "leave", None, first, None),
        (department, "change", first, second, None),
        (department, "undo", second, None, None),
        (club_type, "leave", None, third, None),
        (club_type, "change", third, second, None),
        (club_type, "undo", second, None, None),
    ]


def test_rejoin_logs_old_dates(person):
    services.join_club(person, date(2018, 2, 1), None)
    services.leave_club(person, date(2020, 12, 31), None)
    services.join_club(person, date(2023, 5, 1), None)

    entry = AuditEntry.objects.filter(action="club_join", person_id=person.pk).order_by("-pk").first()
    assert entry.changes == {"Eintritt": ["01.02.2018", "01.05.2023"], "Austritt": ["31.12.2020", None]}
