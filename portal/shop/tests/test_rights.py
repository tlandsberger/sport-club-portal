"""Rechte im Shop: verwalten wie Veranstaltungen, bestellen für eigene und vertretene aktive Mitglieder, Bestellungen
sehen."""

from __future__ import annotations

from datetime import timedelta

import pytest

from portal.accounts.models import User
from portal.events.tests import factories as f
from portal.people.models import DepartmentMembership, Representation, RoleKind
from portal.people.services import assign_role
from portal.shop import rights

from .factories import order_with_line, product

pytestmark = pytest.mark.django_db


def test_manage_shop_like_events(users, turnen, athletics):
    def can(name, department):
        return rights.can_manage_shop(users[name], department)

    assert can("turnen_head", turnen) and can("turnen_admin", turnen)
    assert not can("trainer", turnen)
    assert not can("parent", turnen)
    assert not can("athletics_member", athletics)
    assert not can("turnen_head", athletics)
    # Vereinsprodukte nur der Verein
    assert can("club_head", None) and can("club_admin", None)
    assert not can("turnen_head", None) and not can("turnen_admin", None)
    # Verein verwaltet jede aktive Abteilung, nie deaktivierte
    assert can("club_head", athletics) and can("club_admin", turnen)
    athletics.is_active = False
    athletics.save()
    assert not can("club_head", athletics)


def test_managed_owners(users, turnen, athletics):
    assert rights.managed_owners(users["club_admin"]) == [None, turnen, athletics]
    assert rights.managed_owners(users["turnen_head"]) == [turnen]
    assert rights.managed_owners(users["trainer"]) == []


def test_orderable_persons_own_and_represented_active_members(users, turnen, athletics, child):
    parent = users["parent"]
    assert rights.orderable_persons(parent, turnen) == [child]
    assert rights.orderable_persons(parent, None) == [child]  # Kind ist Vereinsmitglied, Elternteil nicht
    assert rights.orderable_persons(parent, athletics) == []
    member = users["athletics_member"]
    assert rights.orderable_persons(member, athletics) == [member.person]
    assert rights.orderable_persons(member, turnen) == []
    # Vertreter, der selbst Mitglied ist: eigene Person zuerst
    head = users["turnen_head"]
    Representation.objects.create(representative=head.person, represented=child)
    assert rights.orderable_persons(head, turnen) == [head.person, child]


def test_orderable_persons_ends_with_membership_or_representation(users, turnen, child):
    parent = users["parent"]
    membership = DepartmentMembership.objects.get(person=child, department=turnen)
    membership.left_on = f.today() - timedelta(days=1)
    membership.save()
    assert rights.orderable_persons(parent, turnen) == []
    membership.left_on = None
    membership.save()
    Representation.objects.filter(represented=child).delete()
    assert rights.orderable_persons(parent, turnen) == []


def test_orderable_persons_none_for_inactive_department(users, turnen):
    turnen.is_active = False
    turnen.save()
    assert rights.orderable_persons(users["turnen_head"], turnen) == []


def test_orderable_by_owner_matches_orderable_persons(users, turnen, athletics, child):
    Representation.objects.create(representative=users["turnen_head"].person, represented=child)
    athletics.is_active = False
    athletics.save()
    for name, user in users.items():
        _, found = rights.orderable_by_owner(user)
        for department in (None, turnen, athletics):
            key = department.pk if department else None
            assert found.get(key, []) == rights.orderable_persons(user, department), (name, department)


def test_view_and_manage_order(users, turnen, athletics, child):
    order = order_with_line(product(turnen), child)
    assert rights.can_view_order(users["parent"], order)
    assert not rights.can_manage_order(users["parent"], order)
    assert rights.can_view_order(users["turnen_admin"], order) and rights.can_manage_order(users["turnen_admin"], order)
    assert not rights.can_view_order(users["trainer"], order)
    assert not rights.can_view_order(users["athletics_member"], order)
    # Vertretung endet → nicht mehr sichtbar
    Representation.objects.filter(represented=child).delete()
    assert not rights.can_view_order(User.objects.get(pk=users["parent"].pk), order)


def test_manager_may_manage_own_order(users, turnen):
    head = users["turnen_head"]
    order = order_with_line(product(turnen), head.person)
    assert rights.can_manage_order(head, order)
    assign_role(head.person, RoleKind.TRAINER, turnen, by=None)
    assert rights.can_view_order(head, order)


def test_inactive_user_has_no_rights(users, turnen):
    head = users["turnen_head"]
    head.is_active = False
    head.save()
    assert not rights.can_manage_shop(head, turnen)
    assert rights.orderable_persons(head, turnen) == []
