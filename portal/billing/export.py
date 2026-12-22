"""CSV je Monat mit allen freigegebenen Abrechnungen (Spec 5.4): Semikolon, UTF-8 mit BOM, eine Zeile je Abrechnung.

Wie beim Excel-Export gilt Eingegebenes nie als Formel. CSV kennt keine Zelltypen, deshalb bekommt Text mit
führendem ``=``, ``+``, ``-``, ``@`` (auch Tabulator, Zeilenumbruch) ein Hochkomma. Rechte prüft der Aufrufer
(``rights.can_review``, über alle Veranstalter nur Vereinsleiter).
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from datetime import date, datetime
from io import StringIO
from typing import Any

from django.utils import timezone
from django.utils.text import slugify

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area

from .formats import hours_text, member_number, month_text
from .models import Claim, ClaimStatus

CONTENT_TYPE = "text/csv; charset=utf-8"
BOM = "\ufeff"
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")
COLUMNS = (
    "Person",
    "Mitgliedsnummer",
    "Monat",
    "Stunden",
    "Betrag",
    "Eingereicht am",
    "Eingereicht von",
    "Freigegeben am",
    "Freigegeben von",
    "Eigene Freigabe",
    "Verspätet",
    "Korrigiert",
    "Ersetzt Freigabe vom",
)


def _cell(value: str) -> str:
    return f"'{value}" if value.startswith(FORMULA_STARTS) else value


def _day(value: datetime | date | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = timezone.localtime(value)
    return f"{value:%d.%m.%Y}"


def _yes(value: object) -> str:
    return "ja" if value else "nein"


def _values(claim: Claim) -> list[str]:
    return [
        claim.person.display_name,
        member_number(claim.person),
        month_text(claim.month),
        hours_text(claim.total_minutes),
        f"{claim.total_amount:.2f}".replace(".", ","),
        _day(claim.submitted_at),
        claim.submitted_by_name,
        _day(claim.decided_at),
        claim.decided_by_name,
        _yes(claim.self_approved),
        _yes(claim.is_late),
        _yes(claim.corrected_from),
        _day(claim.corrected_from),
    ]


def _approved(month: date) -> Any:
    return Claim.objects.filter(month=month, status=ClaimStatus.APPROVED).select_related(
        "person__club_membership", "department"
    )


def _write(header: Iterable[str], rows: Iterable[list[str]]) -> str:
    out = StringIO()
    out.write(BOM)
    writer = csv.writer(out, delimiter=";")
    writer.writerow(header)
    writer.writerows([_cell(value) for value in row] for row in rows)
    return out.getvalue()


def claims_csv(department: Department | None, month: date) -> str:
    """Freigegebene Abrechnungen des Veranstalters (``None`` = Verein) im Monat."""
    claims = _approved(month).filter(department=department)
    claims = claims.order_by("person__last_name", "person__first_name", "pk")
    return _write(COLUMNS, (_values(claim) for claim in claims))


def all_claims_csv(month: date) -> str:
    """Freigegebene Abrechnungen aller Veranstalter im Monat, mit Spalte „Veranstalter“ (nur Vereinsleiter)."""
    claims = _approved(month).order_by("person__last_name", "person__first_name", "department__name", "pk")
    rows = ([claim.department.name if claim.department else "Verein", *_values(claim)] for claim in claims)
    return _write(("Veranstalter", *COLUMNS), rows)


def filename(department: Department | None, month: date) -> str:
    organizer = slugify(department.name) or str(department.pk) if department else "verein"
    return f"abrechnungen-{month:%Y-%m}-{organizer}.csv"


def all_filename(month: date) -> str:
    return f"abrechnungen-{month:%Y-%m}-alle.csv"


def log_download(department: Department | None, month: date, by: Any) -> None:
    organizer = f"Abteilung {department}" if department else "Verein"
    text = f"CSV der Abrechnungen für {month:%m/%Y} ({organizer}) heruntergeladen"
    audit.log(Area.BILLING, "claims_csv", text, actor=by)


def log_all_download(month: date, by: Any) -> None:
    text = f"CSV der Abrechnungen für {month:%m/%Y} (alle Veranstalter) heruntergeladen"
    audit.log(Area.BILLING, "claims_csv", text, actor=by)
