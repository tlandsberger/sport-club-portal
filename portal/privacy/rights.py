"""Rechte im Datenschutz (Spec 5.3). Sichtbarkeit von Personen weiter über ``people.rights``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from portal.people import rights as people_rights
from portal.people.models import Person

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser

    from portal.accounts.models import User

    AnyUser = User | AnonymousUser
else:
    AnyUser = Any


def can_delete(user: AnyUser, person: Person) -> bool:
    """„Person löschen“ auf Wunsch: nur Vereinsleiter und Vereinsadministratoren, nie die eigene Person. Ob die Person
    gerade gelöscht werden darf (letzter Vereinsadministrator, Löschsperre), sagt ``deletion.blocked_reason``."""
    own = people_rights.person_of(user)
    return own is not None and own.pk != person.pk and people_rights.is_club_manager(user)
