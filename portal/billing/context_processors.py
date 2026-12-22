from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import rights


def billing(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkt „Stundensätze“ (``portal.core.navigation``) für Leiter; erst bei Bedarf berechnet."""
    user: Any = getattr(request, "user", None)
    return {"can_manage_rates": SimpleLazyObject(lambda: rights.manages_any_rates(user))}
