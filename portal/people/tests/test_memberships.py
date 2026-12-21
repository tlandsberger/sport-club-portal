from datetime import date

import pytest

from portal.core.models import AuditEntry
from portal.people.models import ClubMembership, Person
from portal.people.services import (
    MembershipError,
    find_duplicates,
    join_club,
    join_department,
    leave_club,
    leave_department,
    person_departments,
)


def test_join_department_requires_club_membership(person, turnen):
    with pytest.raises(MembershipError, match="Vereinsmitglied"):
        join_department(person, turnen, date(2026, 1, 1), by=None)


def test_join_department_before_club_entry_fails(person, turnen):
    join_club(person, date(2026, 3, 1), by=None)
    with pytest.raises(MembershipError, match="vor dem Vereinseintritt"):
        join_department(person, turnen, date(2026, 2, 1), by=None)


def test_rejoin_creates_new_period(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    first = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_department(first, date(2023, 6, 30), by=None)
    join_department(person, turnen, date(2025, 1, 1), by=None)
    assert person.department_memberships.filter(department=turnen).count() == 2
    assert person_departments(person) == [turnen]
    assert person_departments(person, on=date(2024, 1, 1)) == []


def test_overlapping_period_rejected(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    with pytest.raises(MembershipError, match="überschneidet"):
        join_department(person, turnen, date(2022, 1, 1), by=None)


def test_earlier_period_overlapping_open_one_rejected(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2022, 1, 1), by=None)
    with pytest.raises(MembershipError, match="überschneidet"):
        join_department(person, turnen, date(2021, 1, 1), by=None)


def test_leave_before_join_fails(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    membership = join_department(person, turnen, date(2022, 1, 1), by=None)
    with pytest.raises(MembershipError):
        leave_department(membership, date(2021, 1, 1), by=None)
    with pytest.raises(MembershipError):
        leave_club(person, date(2019, 1, 1), by=None)


def test_leave_club_closes_periods(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_club(person, date(2026, 12, 31), by=None)
    assert person.department_memberships.get().left_on == date(2026, 12, 31)
    membership = ClubMembership.objects.get(person=person)
    assert not membership.is_active(date(2027, 1, 1))
    assert membership.is_active(date(2026, 12, 31))


def test_join_club_again_after_leaving(person):
    join_club(person, date(2020, 1, 1), by=None, member_number="A1")
    leave_club(person, date(2021, 1, 1), by=None)
    membership = join_club(person, date(2024, 1, 1), by=None)
    assert membership.left_on is None
    assert membership.joined_on == date(2024, 1, 1)
    assert membership.member_number == "A1"


def test_join_club_twice_while_active_fails(person):
    join_club(person, date(2020, 1, 1), by=None)
    with pytest.raises(MembershipError):
        join_club(person, date(2021, 1, 1), by=None)


def test_duplicate_member_number_rejected(person):
    other = Person.objects.create(first_name="Max", last_name="Muster")
    join_club(person, date(2020, 1, 1), by=None, member_number="7")
    with pytest.raises(MembershipError, match="Mitgliedsnummer"):
        join_club(other, date(2020, 1, 1), by=None, member_number="7")


def test_find_duplicates(person):
    person.birth_date = date(2015, 5, 1)
    person.save()
    assert find_duplicates(" mia ", "MUSTER", date(2015, 5, 1)) == [person]
    assert find_duplicates("Mia", "Muster", None) == []


def test_changes_are_audited(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    assert AuditEntry.objects.filter(person_id=person.pk, action="club_join").exists()


def test_join_department_in_closed_club_is_capped(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    leave_club(person, date(2024, 12, 31), by=None)
    membership = join_department(person, turnen, date(2024, 6, 1), by=None)
    assert membership.left_on == date(2024, 12, 31)


def test_join_department_after_club_leave_rejected(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    leave_club(person, date(2024, 12, 31), by=None)
    with pytest.raises(MembershipError):
        join_department(person, turnen, date(2025, 1, 1), by=None)


def test_leave_department_twice_rejected(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    membership = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_department(membership, date(2022, 1, 1), by=None)
    with pytest.raises(MembershipError, match="bereits"):
        leave_department(membership, date(2022, 6, 1), by=None)


def test_leave_department_after_club_leave_rejected(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    membership = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_club(person, date(2024, 12, 31), by=None)
    membership = person.department_memberships.get()
    membership.left_on = None
    membership.save()
    with pytest.raises(MembershipError, match="Vereinsaustritt"):
        leave_department(membership, date(2025, 3, 1), by=None)


def test_leave_club_twice_rejected(person):
    join_club(person, date(2020, 1, 1), by=None)
    leave_club(person, date(2024, 12, 31), by=None)
    with pytest.raises(MembershipError, match="bereits"):
        leave_club(person, date(2025, 1, 31), by=None)
