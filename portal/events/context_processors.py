from __future__ import annotations

from functools import cache
from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from portal.events import visibility
from portal.people import rights


def events(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkte (``portal.core.navigation``): „Veranstaltungen“ für Abteilungen (der Verein über
    ``can_manage_club``), „Tagesplan“ für Übungsleiter, „Meine Abrechnung“ auch für ihre Vertreter; erst bei Bedarf
    berechnet."""
    user: Any = getattr(request, "user", None)

    @cache
    def trainers() -> set[int]:
        return visibility.trainer_person_ids(user)

    def own_is_trainer() -> bool:
        own = rights.person_of(user)
        return own is not None and own.pk in trainers()

    return {
        "can_manage_any_events": SimpleLazyObject(lambda: rights.managed_departments(user).exists()),
        "is_trainer": SimpleLazyObject(own_is_trainer),
        "has_trainer_persons": SimpleLazyObject(lambda: bool(trainers())),
    }
