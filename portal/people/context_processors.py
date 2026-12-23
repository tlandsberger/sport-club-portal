from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import rights


def people(request: HttpRequest) -> dict[str, Any]:
    """``is_club_admin`` für die Reiter der Vereinseinstellungen; erst bei Bedarf berechnet."""
    user: Any = getattr(request, "user", None)
    return {"is_club_admin": SimpleLazyObject(lambda: rights.is_club_admin(user))}
