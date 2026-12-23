from __future__ import annotations

from typing import Any

from django import template

from portal.club.models import Club, Department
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
