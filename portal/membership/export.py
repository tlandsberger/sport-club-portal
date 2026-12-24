"""Export „SEPA“ (nur Vereinsleiter): Excel mit den Mitgliedschaften am Stichtag – je Mitgliedschaft im Verein bzw. in
einer Abteilung eine Zeile mit Eintritt, Austritt, Tarif, Betrag, Rhythmus und dem am Stichtag laufenden SEPA-Mandat
der Person (volle IBAN). Lassen sich die Bankdaten nicht entschlüsseln, bleibt das Feld leer und die Spalte „Hinweis“
sagt warum. Jeder Export wird protokolliert (ohne Bankdaten). Feste Zahl Abfragen."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from portal.core import audit, crypto
from portal.core.models import Area
from portal.core.xlsx import CONTENT_TYPE as CONTENT_TYPE
from portal.core.xlsx import save, write
from portal.people.models import ClubMembership, DepartmentMembership

from . import mandates, rights
from .mandates_validation import BANK_UNREADABLE
from .models import Mandate, MembershipSettings, TariffAssignment

COLUMNS = [
    "Mitgliedsnummer",
    "Nachname",
    "Vorname",
    "Geburtsdatum",
    "Mitgliedschaft",
    "Eintritt",
    "Austritt",
    "Tarif",
    "Betrag",
    "Zahlungsrhythmus",
    "Kontoinhaber",
    "IBAN",
    "BIC",
    "Mandatsreferenz",
    "Mandatsdatum",
    "Gläubiger-ID",
    "Hinweis",
]


def filename(on: date) -> str:
    return f"sepa-{on:%Y-%m-%d}.xlsx"


def _bank(mandate: Mandate | None) -> tuple[str, str, str]:
    """Kontoinhaber, IBAN und Hinweis; nicht entschlüsselbar: leer mit Hinweis."""
    if mandate is None:
        return "", "", ""
    try:
        holder, iban = mandate.bank()
    except crypto.DecryptError:
        return "", "", BANK_UNREADABLE
    return holder, iban, ""


def rows(on: date, *, only_mandate: bool) -> list[list[Any]]:
    """Kopfzeile und je Mitgliedschaft am Stichtag ``on`` eine Zeile (Verein vor den Abteilungen); ``only_mandate``:
    nur Personen mit einem am Stichtag laufenden Mandat."""
    current = Q(joined_on__lte=on) & (Q(left_on__isnull=True) | Q(left_on__gte=on))
    clubs = list(
        ClubMembership.objects.filter(current)
        .select_related("person")
        .order_by("person__last_name", "person__first_name", "person_id")
    )
    ids = [membership.person_id for membership in clubs]
    found = mandates.active_for(ids, on)
    if only_mandate:
        clubs = [membership for membership in clubs if membership.person_id in found]
        ids = [membership.person_id for membership in clubs]
    periods: dict[int, list[DepartmentMembership]] = {}
    for period in (
        DepartmentMembership.objects.filter(current, person_id__in=ids)
        .select_related("department")
        .order_by("department__position", "department__name", "joined_on")
    ):
        periods.setdefault(period.person_id, []).append(period)
    assigned = {
        (item.person_id, item.department_id): item.tariff
        for item in TariffAssignment.objects.filter(person_id__in=ids).select_related("tariff")
    }
    creditor_id = MembershipSettings.load().creditor_id
    result: list[list[Any]] = [COLUMNS]
    for membership in clubs:
        person = membership.person
        mandate = found.get(person.pk)
        holder, iban, hint = _bank(mandate)
        bank = [
            holder,
            iban,
            mandate.bic if mandate else "",
            mandate.reference if mandate else "",
            mandate.granted_on if mandate else None,
            creditor_id if mandate else "",
            hint,
        ]
        entries: list[tuple[str, Any, Any, int | None]] = [("Verein", membership.joined_on, membership.left_on, None)]
        entries += [
            (period.department.name, period.joined_on, period.left_on, period.department_id)
            for period in periods.get(person.pk, [])
        ]
        for label, joined_on, left_on, department_id in entries:
            tariff = assigned.get((person.pk, department_id))
            result.append(
                [
                    membership.member_number,
                    person.last_name,
                    person.first_name,
                    person.birth_date,
                    label,
                    joined_on,
                    left_on,
                    tariff.name if tariff else "",
                    tariff.amount if tariff else None,
                    tariff.get_interval_display() if tariff else "",
                    *bank,
                ]
            )
    return result


def export_xlsx(on: date, *, only_mandate: bool, by: Any) -> bytes:
    """Arbeitsmappe des Exports, nur für Vereinsleiter (sonst ``PermissionDenied``); protokolliert."""
    if not rights.is_head(by):
        raise PermissionDenied
    data = rows(on, only_mandate=only_mandate)
    book = Workbook()
    sheet: Worksheet = book.active
    sheet.title = "SEPA"
    write(sheet, data)
    unreadable = sum(1 for row in data[1:] if row[-1])
    extra = f", {unreadable} Zeilen mit nicht lesbaren Bankdaten" if unreadable else ""
    audit.log(
        Area.MEMBERSHIP,
        "sepa_export",
        f"SEPA-Export zum {on:%d.%m.%Y}{' (nur mit SEPA-Mandat)' if only_mandate else ''} mit voller IBAN erstellt: "
        f"{len(data) - 1} Zeilen{extra}",
        actor=by,
    )
    return save(book)
