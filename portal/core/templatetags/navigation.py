from __future__ import annotations

from typing import Any

from django import template
from django.urls import reverse

from portal.club.models import Club, Department
from portal.core import areas
from portal.core.areas import CLUB_SCOPE, Item

register = template.Library()


@register.filter
def active_for(item: Item, url_name: str | None) -> bool:
    return item.is_active(url_name)


@register.simple_tag(takes_context=True)
def organizer_suffix(context: template.Context, department: Department | None) -> str:
    """„ – <Veranstalter>“ für Titel von Verwaltungsseiten; leer, wenn der Bereich der Seite (``current_area``) schon
    davor steht. So bleibt erkennbar, für wen eine Seite ohne eigenen Bereich gilt."""
    current: Any = context.get("current_area")
    if getattr(current, "scope", None) == (CLUB_SCOPE if department is None else str(department.pk)):
        return ""
    return f" – {department.name if department else Club.load().name}"


@register.simple_tag(takes_context=True)
def area_url(context: template.Context, url_name: str, department: Department | None, *args: Any) -> str:
    """Seite ``url_name`` des Veranstalters im aktuellen Bereich (``areas.area_url``), z. B. für Zurück-Links."""
    return areas.area_url(context["request"], url_name, department, *args)


@register.filter
def organizer_label(department: Department | None) -> str:
    """Etikett eines Veranstalters in Listen des Vereins: „Verein“ bzw. der Name der Abteilung."""
    return areas.organizer_label(department)


@register.simple_tag(takes_context=True)
def origin_url(context: template.Context, url_name: str, *args: Any) -> str:
    """Wie ``{% url %}``, mit der Herkunft ``?bereich=…`` des aktuellen Bereichs (``areas.origin_query``); für Links
    auf Seiten ohne Segment, die ``{% url … as name %}`` brauchen."""
    return reverse(url_name, args=args) + areas.origin_query(context["request"])
