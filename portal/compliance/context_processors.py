from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import declarations, rights


def compliance(request: HttpRequest) -> dict[str, Any]:
    """Menüpunkte „Vorlagen“ und „Meine Nachweise“ (``portal.core.navigation``); erst bei Bedarf berechnet."""
    user: Any = getattr(request, "user", None)
    return {
        "can_manage_templates": SimpleLazyObject(lambda: rights.manages_any_templates(user)),
        "has_records": SimpleLazyObject(lambda: declarations.has_records(user)),
    }
