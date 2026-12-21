from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from portal.people import rights


def events(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkt „Veranstaltungen“ für Abteilungen (``portal.core.navigation``; der Verein über ``can_manage_club``);
    erst bei Bedarf berechnet."""
    user: Any = getattr(request, "user", None)
    return {"can_manage_any_events": SimpleLazyObject(lambda: rights.managed_departments(user).exists())}
