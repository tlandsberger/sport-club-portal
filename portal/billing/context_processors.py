from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import rights


def billing(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkte „Stundensätze“ und „Abrechnungen“ (``portal.core.navigation``) für Leiter; erst bei Bedarf
    berechnet."""
    user: Any = getattr(request, "user", None)
    leader = SimpleLazyObject(lambda: rights.manages_any_rates(user))
    return {"can_manage_rates": leader, "can_review_claims": leader}
