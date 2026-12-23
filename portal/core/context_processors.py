from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from . import areas


def version_url(version: str) -> str:
    """Link zu den Release-Notes der laufenden Version, beim Stand von main (Testinstanz) zum Commit, sonst zur
    Release-Übersicht."""
    if re.fullmatch(r"\d+\.\d+\.\d+", version):
        return f"{settings.RELEASES_URL}/tag/v{version}"
    if match := re.fullmatch(r"main-([0-9a-f]{7,40})", version):
        return f"{settings.RELEASES_URL.removesuffix('/releases')}/commit/{match[1]}"
    return settings.RELEASES_URL


def portal(request: HttpRequest) -> dict[str, Any]:
    """Version des Portals, Bereiche des Benutzers (``areas``), aktueller Bereich (``current_area``), dessen Menü
    (``area_menu``), die Einträge des Umschalters (``area_switcher``) und ``area_origin`` (``?bereich=…`` für Links auf
    Seiten ohne Segment, ``areas.origin_query``); alles erst bei Bedarf berechnet.
    Die Vereinsdaten (``club``) liefert ``portal.club``."""
    user = getattr(request, "user", None)
    return {
        "portal_version": settings.VERSION,
        "portal_version_url": version_url(settings.VERSION),
        "areas": SimpleLazyObject(lambda: areas.request_areas(request)),
        "current_area": SimpleLazyObject(lambda: areas.current_area(request)),
        "area_menu": SimpleLazyObject(
            lambda: areas.menu(areas.current_area(request), user, areas.request_viewer(request))
        ),
        "area_switcher": SimpleLazyObject(lambda: areas.switcher(request)),
        "area_origin": SimpleLazyObject(lambda: areas.origin_query(request)),
    }
