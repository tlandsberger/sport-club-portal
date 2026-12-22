"""Schreibweisen für PDF und CSV."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.utils import dateformat, translation

from portal.people.models import Person


def hours_text(minutes: int) -> str:
    """Stunden mit zwei Nachkommastellen, z. B. 45 Minuten → „0,75“: Viertelstunden bleiben exakt."""
    hours = (Decimal(minutes) / Decimal(60)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return str(hours).replace(".", ",")


def member_number(person: Person) -> str:
    """Mitgliedsnummer aus der Vereinsmitgliedschaft, sonst leer."""
    membership = getattr(person, "club_membership", None)
    return (membership.member_number or "") if membership else ""


def month_text(month: date) -> str:
    """„November 2026“."""
    with translation.override("de"):
        return dateformat.format(month, "F Y")
