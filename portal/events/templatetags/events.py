from django import template

from portal.club.models import Club, Department

register = template.Library()


@register.filter
def organizer_name(department: Department | None) -> str:
    """Name des Veranstalters: die Abteilung, sonst der Verein."""
    return department.name if department else Club.load().name
