from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.http import HttpRequest


def version_url(version: str) -> str:
    """Link zu den Release-Notes der laufenden Version, beim Stand von main (Testinstanz) zum Commit, sonst zur
    Release-Übersicht."""
    if re.fullmatch(r"\d+\.\d+\.\d+", version):
        return f"{settings.RELEASES_URL}/tag/v{version}"
    if match := re.fullmatch(r"main-([0-9a-f]{7,40})", version):
        return f"{settings.RELEASES_URL.removesuffix('/releases')}/commit/{match[1]}"
    return settings.RELEASES_URL


def portal(request: HttpRequest) -> dict[str, Any]:
    """Version des Portals. Die Vereinsdaten (``club``) liefert ``portal.club``."""
    return {
        "portal_version": settings.VERSION,
        "portal_version_url": version_url(settings.VERSION),
    }
