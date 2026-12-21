"""Einladungen je Person: Der Benutzer ist die Rolle „Benutzer“ einer Person (1:1)."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse

from portal.accounts import setup
from portal.accounts.models import User
from portal.accounts.services import InvitationError, accept, invite
from portal.core.models import AuditEntry
from portal.people.models import RoleKind
from portal.people.services import assign_role


def request_with_session(rf):
    request = rf.post("/", HTTP_USER_AGENT="pytest")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.user = AnonymousUser()
    return request


def test_invite_existing_person_creates_user_on_accept(client, person, rf):
    inv = invite(person, "anna@example.org", by=None)
    user = accept(inv, request_with_session(rf))
    assert user.person == person and user.email == "anna@example.org"


def test_invite_rejects_person_with_user(person_with_user):
    with pytest.raises(InvitationError, match="bereits einen Zugang"):
        invite(person_with_user, "neu@example.org", by=None)


def test_club_admin_gets_staff_on_accept(person, rf):
    assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
    user = accept(invite(person, "a@example.org", by=None), request_with_session(rf))
    assert user.is_staff and user.is_superuser


def complete_setup(rf, email: str = "admin@example.org"):
    request = request_with_session(rf)
    assert setup.accept_code(request, setup.new_code())
    return setup.complete(
        request, club_name="TSV Musterstadt", club_short_name="TSV", first_name="Ada", last_name="Admin", email=email
    )


def test_initial_admin(rf, db):
    user = complete_setup(rf)
    assert user.person.role_assignments.get().kind == "club_admin"
    assert AuditEntry.objects.filter(action="person_create", person_id=user.person_id).exists()
    with pytest.raises(setup.SetupError):
        complete_setup(rf, "zwei@example.org")
    assert User.objects.count() == 1


# Ergänzungen


def test_invite_rejects_address_of_another_user(person, db):
    from portal.accounts.tests.factories import make_user

    make_user("ben@example.org")
    with pytest.raises(InvitationError, match="anderen Benutzer"):
        invite(person, "Ben@Example.org", by=None)


def test_invite_rejects_address_with_open_invitation_for_other_person(person, db):
    from portal.people.models import Person

    invite(Person.objects.create(first_name="Ben"), "ben@example.org", by=None)
    with pytest.raises(InvitationError, match="andere Person"):
        invite(person, "ben@example.org", by=None)


def test_user_reads_name_from_person(person_with_user):
    user = User.objects.get(person=person_with_user)
    assert user.display_name == "Mia Muster" and user.get_short_name() == "Mia"
    assert user.greeting == "Hallo Mia" and str(user) == "Mia Muster"
    assert person_with_user.user == user


def test_user_without_name_shows_email(db):
    from portal.people.models import Person

    user = User.objects.create_user("x@example.org", person=Person.objects.create())
    assert user.display_name == "x@example.org" and user.greeting == "Hallo"


def test_create_superuser_creates_club_admin_person(db):
    user = User.objects.create_superuser("root@example.org", "Sicher-12345!")
    assert user.is_staff and user.is_superuser
    assert user.person.role_assignments.get().kind == RoleKind.CLUB_ADMIN
    assert AuditEntry.objects.filter(action="person_create", person_id=user.person_id).exists()


def test_role_change_after_accept_syncs_staff(person, rf):
    user = accept(invite(person, "a@example.org", by=None), request_with_session(rf))
    assert not user.is_staff
    role = assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
    user.refresh_from_db()
    assert user.is_staff
    from portal.people.services import remove_role

    remove_role(role, by=None)
    user.refresh_from_db()
    assert not user.is_staff and not user.is_superuser


def test_initial_admin_waits_while_admin_is_set_up(rf, db):
    from portal.accounts.tests.factories import make_user

    make_user("chef@example.org", RoleKind.CLUB_ADMIN)
    assert not setup.needs_setup()
    with pytest.raises(setup.SetupError, match="bereits eingerichtet"):
        complete_setup(rf, "neu@example.org")
    assert not User.objects.filter(email="neu@example.org").exists()
