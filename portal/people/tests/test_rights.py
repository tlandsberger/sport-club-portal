"""Zentrales Rechte-Modul: Bezug zu Verein und Abteilung."""

from datetime import date, timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.utils import timezone

from portal.accounts.permissions import rights_required
from portal.club.models import Department
from portal.people.models import DepartmentMembership, Person, Representation, RoleAssignment, RoleKind
from portal.people.rights import (
    administered_departments,
    assignable_roles,
    can_approve,
    can_configure_department,
    can_edit_branding,
    can_edit_contact,
    can_edit_core_data,
    can_edit_field_values,
    can_invite,
    can_link_representation,
    can_manage_access,
    can_manage_departments,
    can_manage_memberships,
    can_remove_role,
    can_view_person,
    department_persons,
    holds_role,
    is_club_admin,
    is_club_head,
    is_club_manager,
    is_self_approval,
    is_within_scope,
    led_departments,
    managed_departments,
    person_of,
    visible_persons,
)
from portal.people.services import leave_department

pytestmark = pytest.mark.django_db

ALL = ["club_head", "club_admin", "turnen_head", "turnen_admin", "trainer", "parent", "athletics_member"]


def expect(true_for: set[str]) -> list[tuple[str, bool]]:
    return [(who, who in true_for) for who in ALL]


# Beispiele aus dem Plan


@pytest.mark.parametrize(
    "who, expected",
    [("club_head", True), ("club_admin", True), ("turnen_head", False), ("turnen_admin", False), ("trainer", False)],
)
def test_can_edit_core_data(who, expected, users, child):
    assert can_edit_core_data(users[who], child) is expected


def test_department_cannot_see_foreign_person(users, athletics_member):
    assert not can_view_person(users["turnen_head"], athletics_member)
    assert athletics_member not in visible_persons(users["turnen_head"])


def test_parent_sees_and_edits_contact_of_child(users, child):
    assert can_view_person(users["parent"], child)
    assert can_edit_contact(users["parent"], child)
    assert not can_edit_core_data(users["parent"], child)


def test_assignable_roles_department_head(users, child, turnen):
    assert set(assignable_roles(users["turnen_head"], child)) == {
        (RoleKind.TRAINER, turnen),
        (RoleKind.DEPARTMENT_HEAD, turnen),
        (RoleKind.DEPARTMENT_ADMIN, turnen),
    }


def test_admins_never_approve(users, child, turnen):
    assert not can_approve(users["club_admin"], turnen, child)
    assert not can_approve(users["turnen_admin"], turnen, child)


def test_self_approval_needs_flag(users, turnen):
    head = users["turnen_head"].person
    assert not can_approve(users["turnen_head"], turnen, head)
    head.role_assignments.filter(kind="department_head").update(allows_self_approval=True)
    assert can_approve(users["turnen_head"], turnen, head)
    assert not can_approve(users["turnen_head"], None, head)


def test_club_head_approves_any_department_but_not_own_club_claim(users, turnen):
    assert can_approve(users["club_head"], turnen, users["trainer"].person)
    assert not can_approve(users["club_head"], None, users["club_head"].person)


def test_inactive_user_has_no_rights(users):
    users["club_admin"].is_active = False
    assert not is_club_admin(users["club_admin"])


# Benutzer und Vereinsrollen


def test_person_of_none_for_anonymous_and_inactive(users):
    assert person_of(AnonymousUser()) is None
    user = users["turnen_head"]
    assert person_of(user) == user.person
    user.is_active = False
    assert person_of(user) is None
    assert not led_departments(user).exists()
    assert not visible_persons(user).exists()


def test_anonymous_has_no_rights(child, turnen):
    anonymous = AnonymousUser()
    assert not is_club_manager(anonymous)
    assert not can_view_person(anonymous, child)
    assert not can_edit_contact(anonymous, child)
    assert not can_approve(anonymous, turnen, child)
    assert not can_edit_branding(anonymous, None)
    assert assignable_roles(anonymous, child) == []


@pytest.mark.parametrize(
    "who, head, admin",
    [
        ("club_head", True, False),
        ("club_admin", False, True),
        ("turnen_head", False, False),
        ("turnen_admin", False, False),
        ("trainer", False, False),
    ],
)
def test_club_roles(users, who, head, admin):
    assert is_club_head(users[who]) is head
    assert is_club_admin(users[who]) is admin
    assert is_club_manager(users[who]) is (head or admin)


# Abteilungen


def test_led_and_administered_departments(users, turnen, athletics):
    archived = Department.objects.create(name="Archiv", is_active=False)
    assert set(led_departments(users["club_head"])) == {turnen, athletics}
    assert not administered_departments(users["club_head"]).exists()
    assert set(administered_departments(users["club_admin"])) == {turnen, athletics}
    assert not led_departments(users["club_admin"]).exists()
    assert list(led_departments(users["turnen_head"])) == [turnen]
    assert not administered_departments(users["turnen_head"]).exists()
    assert list(administered_departments(users["turnen_admin"])) == [turnen]
    assert list(managed_departments(users["turnen_admin"])) == [turnen]
    assert set(managed_departments(users["club_head"])) == {turnen, athletics}
    assert not managed_departments(users["trainer"]).exists()
    assert archived not in managed_departments(users["club_admin"])


def test_managed_departments_without_duplicates(users, turnen):
    RoleAssignment.objects.create(person=users["turnen_head"].person, kind=RoleKind.DEPARTMENT_ADMIN, department=turnen)
    assert list(managed_departments(users["turnen_head"])) == [turnen]


def test_department_persons(users, turnen, athletics, child, athletics_member):
    today = timezone.localdate()
    former = Person.objects.create(first_name="Ex")
    DepartmentMembership.objects.create(
        person=former, department=turnen, joined_on=date(2019, 1, 1), left_on=today - timedelta(days=1)
    )
    future = Person.objects.create(first_name="Bald")
    DepartmentMembership.objects.create(person=future, department=turnen, joined_on=today + timedelta(days=1))
    persons = list(department_persons(turnen))
    expected = {
        child,
        users["parent"].person,  # Vertreter eines aktiven Mitglieds
        users["turnen_head"].person,
        users["turnen_admin"].person,
        users["trainer"].person,
    }
    assert set(persons) == expected
    assert len(persons) == len(expected)  # keine Dubletten
    assert set(department_persons(athletics)) == {athletics_member}


def test_role_holder_without_membership_is_department_person(turnen):
    person = Person.objects.create(first_name="Ohne")
    RoleAssignment.objects.create(person=person, kind=RoleKind.TRAINER, department=turnen)
    assert person in department_persons(turnen)


def test_club_roles_do_not_make_department_persons(users, turnen):
    assert users["club_head"].person not in department_persons(turnen)
    assert users["club_admin"].person not in department_persons(turnen)


def test_representative_of_former_member_is_no_department_person(turnen):
    child = Person.objects.create(first_name="Ex")
    DepartmentMembership.objects.create(
        person=child, department=turnen, joined_on=date(2019, 1, 1), left_on=date(2020, 1, 1)
    )
    parent = Person.objects.create(first_name="Elter")
    Representation.objects.create(representative=parent, represented=child)
    assert parent not in department_persons(turnen)


# Sichtbarkeit


def test_visible_persons(users, child, athletics_member):
    everyone = set(Person.objects.all())
    assert set(visible_persons(users["club_head"])) == everyone
    assert set(visible_persons(users["club_admin"])) == everyone
    turnen_view = set(visible_persons(users["turnen_head"]))
    assert child in turnen_view and users["parent"].person in turnen_view
    assert athletics_member not in turnen_view
    assert users["club_head"].person not in turnen_view
    assert set(visible_persons(users["trainer"])) == {users["trainer"].person}
    assert set(visible_persons(users["parent"])) == {users["parent"].person, child}
    assert set(visible_persons(users["athletics_member"])) == {athletics_member}


def test_visible_persons_without_duplicates(users, child):
    persons = list(visible_persons(users["turnen_head"]))
    assert len(persons) == len(set(persons))


@pytest.mark.parametrize("who, expected", expect({"club_head", "club_admin", "turnen_head", "turnen_admin", "parent"}))
def test_can_view_child(users, child, who, expected):
    assert can_view_person(users[who], child) is expected


@pytest.mark.parametrize("who, expected", expect({"club_head", "club_admin", "parent"}))
def test_can_edit_contact_of_child(users, child, who, expected):
    assert can_edit_contact(users[who], child) is expected


def test_everyone_edits_own_contact(users):
    for user in users.values():
        assert can_edit_contact(user, user.person)


@pytest.mark.parametrize("who, expected", expect({"club_head", "club_admin"}))
def test_can_manage_memberships_and_departments(users, who, expected):
    assert can_manage_memberships(users[who]) is expected
    assert can_manage_departments(users[who]) is expected


# Einladen und Zugänge


@pytest.mark.parametrize("who, expected", expect({"club_head", "club_admin", "turnen_head", "turnen_admin"}))
def test_can_invite_child(users, child, who, expected):
    assert can_invite(users[who], child) is expected


def test_department_cannot_invite_foreign_person(users, athletics_member):
    assert not can_invite(users["turnen_head"], athletics_member)
    assert can_invite(users["club_head"], athletics_member)


def test_manage_access_of_club_admin_only_by_club_admin(users):
    admin = users["club_admin"].person
    assert not can_manage_access(users["club_head"], admin)
    assert can_manage_access(users["club_admin"], admin)
    assert not can_manage_access(users["turnen_head"], admin)


def test_manage_access_of_club_head_only_by_club_manager(users, turnen):
    head = users["club_head"].person
    assert can_manage_access(users["club_admin"], head)
    assert can_manage_access(users["club_head"], head)
    # auch wenn der Vereinsleiter zur Abteilung gehört
    DepartmentMembership.objects.create(person=head, department=turnen, joined_on=date(2020, 1, 1))
    assert not can_invite(users["turnen_head"], head)  # Vereinsrolle: Bezug außerhalb der Abteilung
    assert not can_manage_access(users["turnen_head"], head)
    assert not can_manage_access(users["turnen_admin"], head)


def test_manage_access_role_check_ignores_target_user_state(users, turnen):
    admin_user = users["club_admin"]
    admin_user.is_active = False
    admin_user.save()
    assert not can_manage_access(users["club_head"], admin_user.person)
    lone = Person.objects.create(first_name="Neu")
    RoleAssignment.objects.create(person=lone, kind=RoleKind.CLUB_ADMIN)
    assert not can_manage_access(users["club_head"], lone)


def test_department_head_manages_access_in_own_department_only(users, child, athletics_member):
    assert can_manage_access(users["turnen_head"], child)
    assert can_manage_access(users["turnen_admin"], users["trainer"].person)
    assert not can_manage_access(users["turnen_head"], athletics_member)
    assert not can_manage_access(users["trainer"], child)


# Rollen vergeben


def test_assignable_roles_club_manager(users, child, turnen, athletics):
    expected = {
        (RoleKind.CLUB_HEAD, None),
        (RoleKind.TRAINER, None),
        *((kind, dep) for dep in (turnen, athletics) for kind in (RoleKind.TRAINER, *_department_kinds())),
    }
    # Vereinsadministratoren ernennt nur ein Vereinsadministrator.
    assert set(assignable_roles(users["club_head"], child)) == expected
    assert set(assignable_roles(users["club_admin"], child)) == expected | {(RoleKind.CLUB_ADMIN, None)}


def _department_kinds() -> tuple[RoleKind, RoleKind]:
    return (RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN)


def test_assignable_roles_none_outside_department(users, athletics_member):
    assert assignable_roles(users["turnen_head"], athletics_member) == []
    assert assignable_roles(users["trainer"], athletics_member) == []
    assert assignable_roles(users["parent"], athletics_member) == []


def test_assignable_roles_department_admin(users, turnen):
    assert set(assignable_roles(users["turnen_admin"], users["trainer"].person)) == {
        (RoleKind.TRAINER, turnen),
        (RoleKind.DEPARTMENT_HEAD, turnen),
        (RoleKind.DEPARTMENT_ADMIN, turnen),
    }


# Vertreter


def test_can_link_representation(users, child, athletics_member):
    parent = users["parent"].person
    assert can_link_representation(users["club_head"], athletics_member, child)
    assert can_link_representation(users["turnen_head"], parent, child)
    assert can_link_representation(users["turnen_admin"], users["trainer"].person, child)
    # Vertreter außerhalb der Sicht der Abteilung
    assert not can_link_representation(users["turnen_head"], athletics_member, child)
    # Vertretene Person aus einer anderen Abteilung
    assert not can_link_representation(users["turnen_head"], parent, athletics_member)
    assert not can_link_representation(users["trainer"], parent, child)
    assert not can_link_representation(users["parent"], parent, child)


# Abteilungseinstellungen und Branding


@pytest.mark.parametrize("who, expected", expect({"club_head", "club_admin", "turnen_head", "turnen_admin"}))
def test_can_edit_field_values_turnen(users, turnen, child, who, expected):
    assert can_edit_field_values(users[who], turnen, child) is expected


def test_department_cannot_edit_foreign_field_values(users, athletics, athletics_member):
    assert not can_edit_field_values(users["turnen_head"], athletics, athletics_member)
    assert not can_edit_field_values(users["turnen_admin"], athletics, athletics_member)


def test_field_values_only_for_active_department_members(users, turnen, athletics, athletics_member, child):
    # Vereinsleitung darf alle Abteilungen, aber nur für deren aktive Mitglieder
    assert can_edit_field_values(users["club_admin"], athletics, athletics_member)
    assert not can_edit_field_values(users["club_admin"], turnen, athletics_member)
    membership = DepartmentMembership.objects.get(person=child, department=turnen)
    leave_department(membership, timezone.localdate() - timedelta(days=1), by=None)
    assert not can_edit_field_values(users["turnen_head"], turnen, child)


def test_field_values_never_for_own_person(users, turnen):
    head = users["turnen_head"]
    assert not can_edit_field_values(head, turnen, head.person)
    assert not can_edit_field_values(users["club_admin"], turnen, users["club_admin"].person)


@pytest.mark.parametrize("who, expected", expect({"club_admin", "turnen_admin"}))
def test_can_configure_turnen_and_brand_it(users, turnen, who, expected):
    assert can_configure_department(users[who], turnen) is expected
    assert can_edit_branding(users[who], turnen) is expected


def test_department_admin_cannot_configure_foreign_department(users, athletics):
    assert not can_configure_department(users["turnen_admin"], athletics)
    assert can_configure_department(users["club_admin"], athletics)


@pytest.mark.parametrize("who, expected", expect({"club_admin"}))
def test_club_branding_only_club_admin(users, who, expected):
    assert can_edit_branding(users[who], None) is expected


# Freigaben


@pytest.mark.parametrize("who, expected", expect({"club_head", "turnen_head"}))
def test_can_approve_trainer_in_turnen(users, turnen, who, expected):
    assert can_approve(users[who], turnen, users["trainer"].person) is expected


def test_department_head_cannot_approve_foreign_department(users, athletics, athletics_member):
    assert not can_approve(users["turnen_head"], athletics, athletics_member)
    assert can_approve(users["club_head"], athletics, athletics_member)


def test_club_events_only_club_head(users):
    trainer = users["trainer"].person
    assert can_approve(users["club_head"], None, trainer)
    assert not can_approve(users["turnen_head"], None, trainer)
    assert not can_approve(users["club_admin"], None, trainer)


def test_representative_counts_as_self_approval(users, turnen, child):
    parent = users["parent"].person
    RoleAssignment.objects.create(person=parent, kind=RoleKind.DEPARTMENT_HEAD, department=turnen)
    assert is_self_approval(users["parent"], child)
    assert not can_approve(users["parent"], turnen, child)
    parent.role_assignments.update(allows_self_approval=True)
    assert can_approve(users["parent"], turnen, child)


def test_self_approval_flag_only_for_that_department(users, turnen, athletics):
    head = users["turnen_head"].person
    head.role_assignments.update(allows_self_approval=True)
    RoleAssignment.objects.create(person=head, kind=RoleKind.DEPARTMENT_HEAD, department=athletics)
    assert can_approve(users["turnen_head"], turnen, head)
    assert not can_approve(users["turnen_head"], athletics, head)


def test_club_head_never_approves_own_claims(users, turnen):
    head = users["club_head"].person
    assert is_self_approval(users["club_head"], head)
    assert not can_approve(users["club_head"], turnen, head)


def test_is_self_approval(users, child):
    assert is_self_approval(users["trainer"], users["trainer"].person)
    assert is_self_approval(users["parent"], child)
    assert not is_self_approval(users["turnen_head"], child)
    assert not is_self_approval(AnonymousUser(), child)


# Ansichten


def test_rights_required(rf, users):
    view = rights_required(is_club_head)(lambda request: HttpResponse("ok"))
    request = rf.get("/")
    request.user = AnonymousUser()
    assert view(request).status_code == 302
    request.user = users["trainer"]
    with pytest.raises(PermissionDenied):
        view(request)
    request.user = users["club_head"]
    assert view(request).status_code == 200


# Fix-Runde 1: kein Übernehmen von Zugängen über Abteilungsgrenzen (Ruling 9)


def test_takeover_of_department_head_elsewhere_is_blocked(users, child, athletics, client_for):
    from django.urls import reverse

    parent_user = users["parent"]
    RoleAssignment.objects.create(person=parent_user.person, kind=RoleKind.DEPARTMENT_HEAD, department=athletics)
    assert not is_within_scope(users["turnen_head"], parent_user.person)
    assert not can_invite(users["turnen_head"], parent_user.person)
    assert not can_manage_access(users["turnen_head"], parent_user.person)
    client = client_for("turnen_head")
    response = client.post(
        reverse("user_email_change", args=[parent_user.pk]), {"action": "change", "email": "tom@example.org"}
    )
    assert response.status_code == 403
    response = client.post(reverse("reinvite_user", args=[parent_user.pk]), {"action": "link"})
    assert response.status_code == 403
    assert can_manage_access(users["club_head"], parent_user.person)


def test_person_only_in_turnen_stays_manageable(users, child):
    for person in (child, users["parent"].person, users["trainer"].person):
        assert is_within_scope(users["turnen_head"], person)
        assert can_invite(users["turnen_head"], person)
        assert can_manage_access(users["turnen_head"], person)


def test_representative_of_athletics_member_not_manageable(users, athletics_member):
    parent = users["parent"].person
    Representation.objects.create(representative=parent, represented=athletics_member)
    assert not is_within_scope(users["turnen_head"], parent)
    assert not can_manage_access(users["turnen_head"], parent)


def test_representative_of_person_without_department_not_in_scope(users):
    parent = users["parent"].person
    Representation.objects.create(representative=parent, represented=Person.objects.create(first_name="Nur"))
    assert not is_within_scope(users["turnen_head"], parent)


def test_role_in_inactive_foreign_department_leaves_scope(users):
    archived = Department.objects.create(name="Archiv", is_active=False)
    trainer = users["trainer"].person
    RoleAssignment.objects.create(person=trainer, kind=RoleKind.TRAINER, department=archived)
    assert not is_within_scope(users["turnen_head"], trainer)


def test_club_trainer_without_department_leaves_scope(users):
    trainer = users["trainer"].person
    RoleAssignment.objects.create(person=trainer, kind=RoleKind.TRAINER)
    assert not is_within_scope(users["turnen_head"], trainer)


def test_member_of_two_departments_leaves_scope(users, athletics):
    trainer = users["trainer"].person
    DepartmentMembership.objects.create(person=trainer, department=athletics, joined_on=date(2020, 1, 1))
    assert not can_invite(users["turnen_head"], trainer)


def test_club_manager_scope_is_everything(users, athletics_member):
    assert is_within_scope(users["club_head"], athletics_member)
    assert not is_within_scope(AnonymousUser(), athletics_member)


# Ruling 10 und 11: Vereinsadministratoren, eigene Rollen


def test_only_club_admin_removes_club_admin(users):
    other = Person.objects.create(first_name="Zweit")
    assignment = RoleAssignment.objects.create(person=other, kind=RoleKind.CLUB_ADMIN)
    assert not can_remove_role(users["club_head"], assignment)
    assert can_remove_role(users["club_admin"], assignment)
    assert not can_remove_role(users["turnen_admin"], assignment)


def test_can_remove_role_department(users, turnen, athletics):
    trainer_role = users["trainer"].person.role_assignments.get()
    assert can_remove_role(users["turnen_head"], trainer_role)
    assert can_remove_role(users["club_head"], trainer_role)
    assert not can_remove_role(users["trainer"], trainer_role)  # eigene Rolle
    foreign = RoleAssignment.objects.create(
        person=users["athletics_member"].person, kind=RoleKind.TRAINER, department=athletics
    )
    assert not can_remove_role(users["turnen_head"], foreign)
    club_trainer = RoleAssignment.objects.create(person=users["trainer"].person, kind=RoleKind.TRAINER)
    assert not can_remove_role(users["turnen_head"], club_trainer)
    assert can_remove_role(users["club_head"], club_trainer)


def test_club_manager_removes_role_in_inactive_department(users):
    archived = Department.objects.create(name="Archiv", is_active=False)
    role = RoleAssignment.objects.create(person=users["trainer"].person, kind=RoleKind.TRAINER, department=archived)
    assert can_remove_role(users["club_admin"], role)


def test_nobody_changes_own_roles(users):
    for name in ("club_head", "club_admin", "turnen_head", "turnen_admin"):
        user = users[name]
        assert assignable_roles(user, user.person) == []
        for assignment in user.person.role_assignments.all():
            assert not can_remove_role(user, assignment)


def test_no_own_representation(users, child):
    head = users["turnen_head"].person
    assert not can_link_representation(users["turnen_head"], head, child)
    assert not can_link_representation(users["turnen_head"], users["parent"].person, head)
    assert not can_link_representation(users["club_head"], users["club_head"].person, child)


def test_department_links_only_to_active_members(users, child):
    parent = users["parent"].person
    trainer = users["trainer"].person
    # Der Übungsleiter ist aktives Mitglied; der Vertreter selbst ist kein Abteilungsmitglied.
    assert can_link_representation(users["turnen_head"], parent, trainer)
    assert not can_link_representation(users["turnen_head"], trainer, parent)
    DepartmentMembership.objects.filter(person=trainer).delete()
    assert not can_link_representation(users["turnen_head"], parent, trainer)  # nur noch Rolleninhaber


def test_department_link_requires_scope(users, child, athletics):
    parent = users["parent"].person
    RoleAssignment.objects.create(person=parent, kind=RoleKind.DEPARTMENT_HEAD, department=athletics)
    assert not can_link_representation(users["turnen_head"], parent, users["trainer"].person)
    assert can_link_representation(users["club_head"], parent, users["trainer"].person)


# Ruling 12


def test_club_head_approves_for_inactive_department(users):
    archived = Department.objects.create(name="Archiv", is_active=False)
    trainer = users["trainer"].person
    assert can_approve(users["club_head"], archived, trainer)
    RoleAssignment.objects.create(
        person=users["turnen_head"].person, kind=RoleKind.DEPARTMENT_HEAD, department=archived
    )
    assert not can_approve(users["turnen_head"], archived, trainer)


def test_holds_role_ignores_user_state(users):
    admin = users["club_admin"]
    admin.is_active = False
    admin.save()
    assert holds_role(admin.person, RoleKind.CLUB_ADMIN)
    assert holds_role(admin.person, RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN)
    assert not holds_role(admin.person, RoleKind.CLUB_HEAD)
    assert holds_role(users["trainer"].person, "trainer")
