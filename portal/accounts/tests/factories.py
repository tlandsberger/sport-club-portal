"""Benutzer für Tests: Person mit Benutzer und optional Vereinsrollen."""

from __future__ import annotations

from portal.accounts.models import User
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role

PASSWORD = "Sicher-12345!"


def make_user(
    email: str,
    *kinds: RoleKind,
    first_name: str = "",
    last_name: str = "Muster",
    password: str | None = PASSWORD,
    person: Person | None = None,
) -> User:
    if person is None:
        person = Person.objects.create(
            first_name=first_name or email.split("@")[0].title(), last_name=last_name, email=email
        )
    user = User.objects.create_user(email, password=password, person=person)
    for kind in kinds:
        assign_role(person, kind, None, by=None)
    user.refresh_from_db()
    return user
