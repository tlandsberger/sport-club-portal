"""Austrittsdatum ändern und Austritt zurücknehmen (``change_left_on``, ``undo_leave``): protokolliert, mit derselben
Wirkung auf Abteilungen und Rollen wie ``leave_club`` bzw. ``leave_department``."""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people.models import ClubMembership, RoleKind
from portal.people.services import (
    MembershipError,
    assign_role,
    change_left_on,
    join_club,
    join_department,
    leave_club,
    leave_department,
    undo_leave,
)

pytestmark = pytest.mark.django_db

# Feste Tage in der Zukunft, relativ zu heute (Austritte lassen sich nur bis zum Austrittsdatum zurücknehmen).
Y = timezone.localdate().year + 4


def _today() -> date:
    return timezone.localdate()


def test_change_club_date_caps_departments_and_logs(person, turnen, athletics):
    join_club(person, date(2020, 1, 1), by=None)
    gym = join_department(person, turnen, date(2021, 1, 1), by=None)
    track = join_department(person, athletics, date(2021, 1, 1), by=None)
    leave_department(track, date(Y, 3, 31), by=None)
    leave_club(person, date(Y, 6, 30), by=None)
    club = ClubMembership.objects.get(person=person)
    change_left_on(club, date(Y, 2, 28), by=None)
    club.refresh_from_db()
    gym.refresh_from_db()
    track.refresh_from_db()
    assert club.left_on == date(Y, 2, 28)
    assert gym.left_on == date(Y, 2, 28) and track.left_on == date(Y, 2, 28)
    entry = AuditEntry.objects.get(person_id=person.pk, action="club_left_on_change")
    assert f"28.02.{Y}" in entry.summary and f"30.06.{Y}" in entry.summary
    # Später: Abteilungen bleiben (wer sie verlängert, entscheidet der Aufrufer).
    change_left_on(club, date(Y, 12, 31), by=None)
    gym.refresh_from_db()
    assert gym.left_on == date(Y, 2, 28)


def test_change_club_date_checks(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    club = ClubMembership.objects.get(person=person)
    with pytest.raises(MembershipError, match="ist nicht aus"):
        change_left_on(club, date(Y, 1, 1), by=None)
    join_department(person, turnen, date(2025, 1, 1), by=None)
    leave_club(person, date(Y, 6, 30), by=None)
    club.refresh_from_db()
    with pytest.raises(MembershipError, match="vor dem Eintritt"):
        change_left_on(club, date(2019, 1, 1), by=None)
    with pytest.raises(MembershipError, match="Eintritt in eine Abteilung"):
        change_left_on(club, date(2024, 1, 1), by=None)


def test_change_club_date_into_past_removes_department_roles(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2020, 1, 1), by=None)
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    leave_club(person, _today() + timedelta(days=30), by=None)
    club = ClubMembership.objects.get(person=person)
    change_left_on(club, _today() + timedelta(days=10), by=None)
    assert person.role_assignments.exists()
    change_left_on(club, _today() - timedelta(days=1), by=None)
    assert not person.role_assignments.exists()


def test_change_department_date(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    gym = join_department(person, turnen, date(2021, 1, 1), by=None)
    with pytest.raises(MembershipError, match="ist nicht aus"):
        change_left_on(gym, date(Y, 1, 1), by=None)
    leave_department(gym, date(Y, 3, 31), by=None)
    change_left_on(gym, date(Y, 6, 30), by=None)
    gym.refresh_from_db()
    assert gym.left_on == date(Y, 6, 30)
    assert AuditEntry.objects.filter(person_id=person.pk, action="department_left_on_change").exists()
    leave_club(person, date(Y, 12, 31), by=None)
    with pytest.raises(MembershipError, match="Vereinsaustritt"):
        change_left_on(gym, date(Y + 1, 1, 31), by=None)
    with pytest.raises(MembershipError, match="vor dem Eintritt"):
        change_left_on(gym, date(2020, 1, 1), by=None)


def test_undo_club_leave(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    gym = join_department(person, turnen, date(2021, 1, 1), by=None)
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    leave_club(person, _today() + timedelta(days=30), by=None)
    club = ClubMembership.objects.get(person=person)
    undo_leave(club, by=None)
    club.refresh_from_db()
    gym.refresh_from_db()
    assert club.left_on is None
    # Abteilungen stellt der Aufrufer gezielt wieder her; Rollen gab es bis zum Austrittstag noch.
    assert gym.left_on == _today() + timedelta(days=30)
    assert person.role_assignments.exists()
    assert AuditEntry.objects.filter(person_id=person.pk, action="club_leave_undo").exists()
    with pytest.raises(MembershipError, match="ist nicht aus"):
        undo_leave(club, by=None)


def test_undo_only_until_leave_date(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    gym = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_department(gym, _today() - timedelta(days=1), by=None)
    with pytest.raises(MembershipError, match="bis zum Austrittsdatum"):
        undo_leave(gym, by=None)
    leave_club(person, _today() - timedelta(days=1), by=None)
    with pytest.raises(MembershipError, match="bis zum Austrittsdatum"):
        undo_leave(ClubMembership.objects.get(person=person), by=None)


def test_undo_on_leave_date(person):
    join_club(person, date(2020, 1, 1), by=None)
    leave_club(person, _today(), by=None)
    club = ClubMembership.objects.get(person=person)
    undo_leave(club, by=None)
    club.refresh_from_db()
    assert club.left_on is None


def test_undo_department_leave_follows_club(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    gym = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_department(gym, _today() + timedelta(days=10), by=None)
    undo_leave(gym, by=None)
    gym.refresh_from_db()
    assert gym.left_on is None
    assert AuditEntry.objects.filter(person_id=person.pk, action="department_leave_undo").exists()
    # Tritt die Person zugleich aus dem Verein aus, endet die Abteilung mit dem Verein.
    leave_department(gym, _today() + timedelta(days=10), by=None)
    leave_club(person, _today() + timedelta(days=40), by=None)
    gym.refresh_from_db()
    undo_leave(gym, by=None)
    gym.refresh_from_db()
    assert gym.left_on == _today() + timedelta(days=40)


def test_undo_department_leave_refuses_overlap(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    gym = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_department(gym, _today() + timedelta(days=10), by=None)
    join_department(person, turnen, _today() + timedelta(days=20), by=None)
    with pytest.raises(MembershipError, match="überschneidet"):
        undo_leave(gym, by=None)
