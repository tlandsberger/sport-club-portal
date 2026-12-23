from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import branding, services


def club(request: HttpRequest) -> dict[str, Any]:
    """Verein und Vereinsbranding (Navigation, Kopf, Anmeldung, Icons)."""
    club = services.current_club(request)
    return {
        "club": club,
        "multi_department": services.is_multi_department(),
        "club_brand": SimpleLazyObject(lambda: branding.effective(None, club=club)),
        "theme_color": SimpleLazyObject(lambda: branding.theme_color(club)),
    }
