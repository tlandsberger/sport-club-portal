"""Branding in Vorlagen: ``{% brand department as brand %}`` liefert das wirksame Branding (``branding.Brand``)."""

from __future__ import annotations

from typing import Any

from django import template
from django.conf import settings

from portal.club import branding as service
from portal.club.models import Club, Department

register = template.Library()


@register.simple_tag(takes_context=True)
def brand(context: template.Context, department: Any = None) -> service.Brand:
    """Branding der Abteilung (Objekt oder Primärschlüssel); ohne Abteilung das des Vereins. Nutzt den Verein aus
    dem Kontext, wenn vorhanden (so lädt eine Seite den Verein nur einmal)."""
    if department is not None and not isinstance(department, Department):
        text = str(department).strip()
        department = Department.objects.filter(pk=int(text)).first() if text.isdigit() else None
    club = context.get("club")
    return service.effective(department, club=club if isinstance(club, Club) else None)


@register.filter
def absolute(url: str) -> str:
    """Absolute URL mit ``PORTAL_BASE_URL``, z. B. für Bilder in Mails."""
    return f"{settings.BASE_URL}{url}" if url and url.startswith("/") else url


@register.simple_tag(takes_context=True)
def icon_url(context: template.Context, name: str) -> str:
    """URL eines App-Icons; nutzt den Verein aus dem Kontext, wenn vorhanden."""
    club = context.get("club")
    return service.icon_url(name, getattr(club, "branding_version", None))
