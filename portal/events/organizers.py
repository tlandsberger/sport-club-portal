"""Veranstalter in URLs: ``verein`` oder die ID einer aktiven Abteilung."""

from __future__ import annotations

from django.http import Http404

from portal.club.models import Department
from portal.core.areas import CLUB_SCOPE as CLUB_SCOPE  # ``verein``, auch das Segment des Bereichs „Verein“


def parse_scope(scope: str) -> Department | None:
    """``None`` steht für den Verein; Unbekanntes und inaktive Abteilungen → 404."""
    if scope == CLUB_SCOPE:
        return None
    if scope.isascii() and scope.isdigit():
        department = Department.objects.filter(pk=int(scope), is_active=True).first()
        if department is not None:
            return department
    raise Http404


def scope_of(department: Department | None) -> str:
    return CLUB_SCOPE if department is None else str(department.pk)
