from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import declarations, rights


def compliance(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkte „Vorlagen“, „Meine Nachweise“ und „Nachweise prüfen“ (``portal.core.navigation``); erst bei Bedarf
    berechnet."""
    user: Any = getattr(request, "user", None)
    flags: Any = SimpleLazyObject(lambda: rights.menu_flags(user))
    return {
        "can_manage_templates": SimpleLazyObject(lambda: flags["templates"]),
        "has_records": SimpleLazyObject(lambda: declarations.has_records(user)),
        "reviews_proofs": SimpleLazyObject(lambda: flags["reviews"]),
    }
