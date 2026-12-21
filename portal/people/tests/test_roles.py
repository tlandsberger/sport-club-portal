from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind
from portal.people.services import (
    MembershipError,
    assign_role,
    join_club,
    join_department,
    leave_club,
    link_representative,
    recipients,
    remove_role,
    remove_roles_after_leaving,
    role_labels,
    unlink_representative,
)


def _member_with_roles(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assign_role(person, RoleKind.CLUB_HEAD, None, by=None)


def kinds(person):
    return sorted(person.role_assignments.values_list("kind", flat=True))


@pytest.mark.parametrize("days_ago", [1, 30])
def test_leave_club_in_past_closes_department_roles(person, turnen, days_ago):
    _member_with_roles(person, turnen)
    leave_club(person, timezone.localdate() - timedelta(days=days_ago), by=None)
    assert kinds(person) == ["club_head"]


def test_leave_club_today_keeps_department_roles_until_next_day(person, turnen):
    _member_with_roles(person, turnen)
    today = timezone.localdate()
    leave_club(person, today, by=None)
    assert kinds(person) == ["club_head", "trainer"]
    assert remove_roles_after_leaving(today) == 0
    assert remove_roles_after_leaving(today + timedelta(days=1)) == 1
    assert kinds(person) == ["club_head"]


def test_leave_club_in_future_keeps_department_roles_until_the_day_after(person, turnen):
    _member_with_roles(person, turnen)
    left_on = timezone.localdate() + timedelta(days=10)
    leave_club(person, left_on, by=None)
    assert kinds(person) == ["club_head", "trainer"]
    assert remove_roles_after_leaving(left_on) == 0
    assert kinds(person) == ["club_head", "trainer"]
    assert remove_roles_after_leaving(left_on + timedelta(days=1)) == 1
    assert kinds(person) == ["club_head"]
    entry = AuditEntry.objects.get(action="role_remove", person_id=person.pk)
    assert entry.actor is None and entry.actor_name == ""
    assert "automatisch" in entry.summary
    assert remove_roles_after_leaving(left_on + timedelta(days=2)) == 0


def test_job_keeps_roles_assigned_after_leaving(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    leave_club(person, timezone.localdate() - timedelta(days=30), by=None)
    # Ehemaliges Mitglied wird externer Übungsleiter
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assert remove_roles_after_leaving() == 0
    assert kinds(person) == ["trainer"]


def test_job_ignores_members_without_leaving_date(person, turnen):
    _member_with_roles(person, turnen)
    assert remove_roles_after_leaving() == 0
    assert kinds(person) == ["club_head", "trainer"]


def test_job_is_registered_daily():
    from portal.core import scheduler
    from portal.people.services import remove_roles_after_leaving_job

    assert remove_roles_after_leaving_job in scheduler._daily


def test_role_constraints(person, turnen):
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.DEPARTMENT_HEAD, None, by=None)
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.CLUB_HEAD, turnen, by=None)
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.TRAINER, turnen, by=None, allows_self_approval=True)


def test_self_approval_only_for_department_head(person, turnen):
    role = assign_role(person, RoleKind.DEPARTMENT_HEAD, turnen, by=None, allows_self_approval=True)
    assert role.allows_self_approval


def test_duplicate_role_rejected(person, turnen):
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assign_role(person, RoleKind.TRAINER, None, by=None)
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.TRAINER, None, by=None)


def test_non_member_may_hold_function_roles(person, turnen, athletics):
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assert "Übungsleiter (Turnen)" in role_labels(person)


def test_single_department_label_without_name(person, turnen):
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
    assert role_labels(person) == ["Übungsleiter", "Vereinsadministrator"]


def test_remove_role_audited(person, turnen):
    role = assign_role(person, RoleKind.TRAINER, turnen, by=None)
    remove_role(role, by=None)
    assert not person.role_assignments.exists()
    assert AuditEntry.objects.filter(person_id=person.pk, action="role_remove").exists()


def test_club_admin_syncs_staff_flags(person):
    from portal.accounts.models import User

    user = User.objects.create_user("mia@example.org", person=person)
    role = assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
    user.refresh_from_db()
    assert user.is_staff and user.is_superuser
    remove_role(role, by=None)
    user.refresh_from_db()
    assert not user.is_staff and not user.is_superuser


def test_representation_not_self(person):
    with pytest.raises(MembershipError):
        link_representative(person, person, by=None)


def test_representation_link_unlink(person):
    make_minor(person)
    parent = Person.objects.create(first_name="Eva", last_name="Muster")
    rep = link_representative(parent, person, by=None)
    assert list(person.representatives.all()) == [rep]
    with pytest.raises(MembershipError):
        link_representative(parent, person, by=None)
    unlink_representative(rep, by=None)
    assert not person.representatives.exists()
    assert AuditEntry.objects.filter(person_id=person.pk, action="representative_unlink").exists()


def test_recipients_own_user_else_representatives(person, monkeypatch):
    make_minor(person)
    parent = Person.objects.create(first_name="Eva", last_name="Muster")
    link_representative(parent, person, by=None)
    users: dict[int, SimpleNamespace] = {}
    monkeypatch.setattr(Person, "user", property(lambda self: users.get(self.pk)), raising=False)
    assert recipients(person) == []
    users[parent.pk] = SimpleNamespace(is_active=True)
    assert recipients(person) == [users[parent.pk]]
    users[person.pk] = SimpleNamespace(is_active=True)
    assert recipients(person) == [users[person.pk]]
    users[person.pk].is_active = False
    assert recipients(person) == [users[parent.pk]]


def make_minor(person):
    """Vertreten werden nur Minderjährige mit Geburtsdatum."""
    person.birth_date = date(2015, 5, 1)
    person.save()


def test_representation_requires_minor_with_birth_date(person):
    parent = Person.objects.create(first_name="Eva", last_name="Muster")
    with pytest.raises(MembershipError, match="Geburtsdatum"):
        link_representative(parent, person, by=None)
    person.birth_date = date(2000, 1, 1)
    person.save()
    with pytest.raises(MembershipError, match="volljährig"):
        link_representative(parent, person, by=None)
    assert not person.representatives.exists()


def test_is_adult_on_birthday(person):
    from portal.people.services import is_adult

    person.birth_date = date(2008, 3, 1)
    assert not is_adult(person, on=date(2026, 2, 28))
    assert is_adult(person, on=date(2026, 3, 1))
