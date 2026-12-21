"""Rechte mit Veranstalterbezug (``can_manage_events``, ``can_configure_events``, ``is_trainer_for``)."""

import pytest

from portal.people import rights
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role

ALL = ("verein", "turnen", "athletics")


def _departments(turnen, athletics):
    return {"verein": None, "turnen": turnen, "athletics": athletics}


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("club_head", ALL),
        ("club_admin", ALL),
        ("turnen_head", ("turnen",)),
        ("turnen_admin", ("turnen",)),
        ("trainer", ()),
        ("parent", ()),
        ("athletics_member", ()),
    ],
)
def test_can_manage_events_matrix(users, turnen, athletics, name, allowed):
    for key, department in _departments(turnen, athletics).items():
        assert rights.can_manage_events(users[name], department) is (key in allowed), key


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("club_head", ()),
        ("club_admin", ALL),
        ("turnen_head", ()),
        ("turnen_admin", ("turnen",)),
        ("trainer", ()),
        ("parent", ()),
        ("athletics_member", ()),
    ],
)
def test_can_configure_events_matrix(users, turnen, athletics, name, allowed):
    for key, department in _departments(turnen, athletics).items():
        assert rights.can_configure_events(users[name], department) is (key in allowed), key


def test_inactive_department_is_not_managed(users, turnen):
    turnen.is_active = False
    turnen.save()
    for name in ("club_admin", "turnen_head", "turnen_admin"):
        assert rights.can_manage_events(users[name], turnen) is False
        assert rights.can_configure_events(users[name], turnen) is False


def test_event_organizers(users, turnen, athletics):
    assert rights.event_organizers(users["club_head"]) == [None, turnen, athletics]
    assert rights.event_organizers(users["club_admin"]) == [None, turnen, athletics]
    assert rights.event_organizers(users["turnen_head"]) == [turnen]
    assert rights.event_organizers(users["turnen_admin"]) == [turnen]
    assert rights.event_organizers(users["trainer"]) == []
    assert rights.event_organizers(users["parent"]) == []


def test_is_trainer_for(db, turnen, athletics):
    department_trainer = Person.objects.create(first_name="Theo", last_name="Muster")
    assign_role(department_trainer, RoleKind.TRAINER, turnen, by=None)
    club_trainer = Person.objects.create(first_name="Vera", last_name="Muster")
    assign_role(club_trainer, RoleKind.TRAINER, None, by=None)
    nobody = Person.objects.create(first_name="Nora", last_name="Muster")

    assert rights.is_trainer_for(department_trainer, turnen) is True
    assert rights.is_trainer_for(department_trainer, athletics) is False
    assert rights.is_trainer_for(department_trainer, None) is True
    assert rights.is_trainer_for(club_trainer, None) is True
    assert rights.is_trainer_for(club_trainer, turnen) is False
    assert rights.is_trainer_for(nobody, None) is False


def test_is_trainer_for_ignores_inactive_departments(db, turnen):
    person = Person.objects.create(first_name="Theo", last_name="Muster")
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    turnen.is_active = False
    turnen.save()

    assert rights.is_trainer_for(person, turnen) is False
    assert rights.is_trainer_for(person, None) is False
