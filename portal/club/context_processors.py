from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from portal.people import rights

from . import branding, services


def club(request: HttpRequest) -> dict[str, Any]:
    """Verein, Vereinsbranding (Navigation, Kopf, Anmeldung, Icons) und die Menüpunkte „Verein“/„Abteilungen“."""
    user: Any = getattr(request, "user", None)
    club = services.current_club(request)
    return {
        "club": club,
        "multi_department": services.is_multi_department(),
        "club_brand": SimpleLazyObject(lambda: branding.effective(None, club=club)),
        "theme_color": SimpleLazyObject(lambda: branding.theme_color(club)),
        "can_manage_club": SimpleLazyObject(lambda: rights.is_club_manager(user)),
        "can_configure_departments": SimpleLazyObject(lambda: rights.administered_departments(user).exists()),
    }
