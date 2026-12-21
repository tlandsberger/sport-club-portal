from typing import Any

from django import template

from portal.club.models import Club, Department
from portal.events import agenda

register = template.Library()


@register.filter
def organizer_name(department: Department | None) -> str:
    """Name des Veranstalters: die Abteilung, sonst der Verein."""
    return department.name if department else Club.load().name


@register.simple_tag
def next_entries(user: Any) -> list[Any]:
    """Die nächsten Termine des Benutzers für die Startseite (``agenda.next_entries``)."""
    return agenda.next_entries(user)
