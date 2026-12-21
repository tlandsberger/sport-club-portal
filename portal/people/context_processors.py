from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import rights


def _can_see_people(user: Any) -> bool:
    """„Personen“ im Menü: Manager des Vereins oder wer mehr als die eigene Person sieht."""
    if rights.person_of(user) is None:
        return False
    return rights.is_club_manager(user) or rights.visible_persons(user)[:2].count() > 1


def people(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkte der Personenverwaltung (``portal.core.navigation``); erst bei Bedarf berechnet."""
    user: Any = getattr(request, "user", None)
    return {
        "can_see_people": SimpleLazyObject(lambda: _can_see_people(user)),
        "has_person": SimpleLazyObject(lambda: rights.person_of(user) is not None),
        "is_club_admin": SimpleLazyObject(lambda: rights.is_club_admin(user)),
    }
