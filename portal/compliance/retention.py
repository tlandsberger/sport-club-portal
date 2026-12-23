"""Aufbewahrung (Spec 5.7): nächtlicher Löschjob für Erklärungen, Nachweise und Einwilligungen.

- Erklärung zur Übungsleiterpauschale: ab dem 01.01. des elften Jahres nach dem Bezugsjahr.
- Andere Erklärungen: 3 Jahre nach Ende der Tätigkeit oder nach Ablösung durch eine neuere Abgabe derselben Person
  zur selben Vorlage.
- Nachweise: angenommen mit Ablauf 3 Jahre nach „gültig bis“; unbefristet oder nie angenommen 3 Jahre nach Ende der
  Tätigkeit; abgelehnte zusätzlich 3 Jahre nach der Ablehnung, je nachdem, was eher eintritt (ein abgelehnter
  Nachweis belegt nichts und wird nicht länger gebraucht).
- Führungszeugnis (jeder Stand, auch ungeprüft – der Vermerk ist besonders
  schutzwürdig): 3 Monate nach Ende der Tätigkeit; wer wieder Übungsleiter ist, behält
  ihn.
- Einwilligungen: abgelöste Einträge (es gibt einen jüngeren der Person zur selben Vorlage, auch ein Widerruf) 3 Jahre
  nach dessen Zeitpunkt. Der jüngste Eintrag und der geltende Stand bleiben, solange die Person existiert.

Ende der Tätigkeit ist der festgehaltene letzte Tag (``audience.record_activity``), solange die Person nicht wieder
Übungsleiter ist. Wurde nie ein Tag festgehalten, gilt das jüngste Antwortdatum der Person. Versionen bleiben
(``PROTECT``); Dateien entfernt ``proofs.remove_file`` nach dem Commit. Gelöscht wird je Person in einer kurzen
Transaktion, protokolliert nur die Anzahl je Art.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import pairwise

from django.db import transaction
from django.utils import timezone

from portal.core import audit
from portal.core.models import Area

from . import audience, catalog
from .models import ConsentRecord, Declaration, Feature, Kind, Proof, ProofStatus, Template, TrainerActivity

YEARS = 3
ALLOWANCE_YEARS = 10
POLICE_MONTHS = 3


def add_months(day: date, months: int) -> date:
    """Gleicher Kalendertag ``months`` Monate später; gibt es ihn nicht (29.02., 31.), der letzte des Monats."""
    total = day.month - 1 + months
    year, month = day.year + total // 12, total % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def add_years(day: date, years: int) -> date:
    return add_months(day, 12 * years)


def _local(moment: datetime) -> date:
    return timezone.localdate(moment)


@dataclass
class _Person:
    declarations: list[tuple[int, int, int | None, str, date]] = field(default_factory=list)
    proofs: list[tuple[int, str, date | None, date | None, str, date]] = field(default_factory=list)
    consents: list[tuple[int, int, int, datetime]] = field(default_factory=list)  # pk, Vorlage, Version, Zeitpunkt


def _activity_end(person_id: int, rows: _Person, active: set[int], recorded: dict[int, date]) -> date | None:
    """Ende der Tätigkeit; ``None``, solange die Person Übungsleiter ist. Ersatz: jüngstes Antwortdatum."""
    if person_id in active:
        return None
    if person_id in recorded:
        return recorded[person_id]
    answered = [row[-1] for row in rows.declarations] + [row[-1] for row in rows.proofs]
    return max(answered) if answered else None


def _due_declarations(rows: _Person, end: date | None, today: date) -> list[int]:
    due = []
    by_template: dict[int, list[tuple[int, int, int | None, str, date]]] = defaultdict(list)
    for row in rows.declarations:
        by_template[row[1]].append(row)
    for answers in by_template.values():
        # Älteste zuerst; die nächste Abgabe löst die vorige ab.
        answers.sort(key=lambda row: (row[4], row[0]))
        for index, (pk, _template, year, feature, given_on) in enumerate(answers):
            if feature == Feature.TRAINER_ALLOWANCE:
                if today >= date((year or given_on.year) + ALLOWANCE_YEARS + 1, 1, 1):
                    due.append(pk)
                continue
            successor = answers[index + 1][4] if index + 1 < len(answers) else None
            if (end and today >= add_years(end, YEARS)) or (successor and today >= add_years(successor, YEARS)):
                due.append(pk)
    return due


def _due_proofs(rows: _Person, end: date | None, today: date) -> tuple[list[int], list[int]]:
    """Fällige Nachweise und Führungszeugnis-Vermerke."""
    plain, police = [], []
    for pk, status, valid_until, rejected_on, feature, _submitted_on in rows.proofs:
        if feature == Feature.POLICE_CERTIFICATE:
            if end and today >= add_months(end, POLICE_MONTHS):
                police.append(pk)
        elif status == ProofStatus.ACCEPTED and valid_until:
            if today >= add_years(valid_until, YEARS):
                plain.append(pk)
        elif (end and today >= add_years(end, YEARS)) or (
            status == ProofStatus.REJECTED and rejected_on and today >= add_years(rejected_on, YEARS)
        ):
            plain.append(pk)
    return plain, police


def _due_consents(rows: _Person, since: dict[int, int], today: date) -> list[int]:
    due = []
    by_template: dict[int, list[tuple[int, int, int, datetime]]] = defaultdict(list)
    for row in rows.consents:
        by_template[row[1]].append(row)
    for template_id, entries in by_template.items():
        entries.sort(key=lambda row: (row[3], row[0]))
        # Der Stand (``consents.current``) ist nicht zwingend der jüngste Eintrag: Er zählt nur auf Versionen ab dem
        # letzten geänderten Inhalt.
        valid = [row[0] for row in entries if row[2] >= since.get(template_id, 0)]
        standing = valid[-1] if valid else None
        for (pk, *_), successor in pairwise(entries):
            if pk != standing and today >= add_years(_local(successor[3]), YEARS):
                due.append(pk)
    return due


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _delete(
    person_id: int, declaration_ids: list[int], proof_ids: list[int], police_count: int, consent_ids: list[int]
) -> None:
    with transaction.atomic():
        ConsentRecord.objects.filter(pk__in=consent_ids).delete()
        Declaration.objects.filter(pk__in=declaration_ids).delete()
        # Einzeln über den Collector, damit ``post_delete`` die Dateien nach dem Commit entfernt.
        Proof.objects.filter(pk__in=proof_ids).delete()
        parts = [
            _plural(len(declaration_ids), "Erklärung", "Erklärungen") if declaration_ids else "",
            _plural(len(proof_ids) - police_count, "Nachweis", "Nachweise") if len(proof_ids) > police_count else "",
            _plural(police_count, "Führungszeugnis-Vermerk", "Führungszeugnis-Vermerke") if police_count else "",
            _plural(len(consent_ids), "Einwilligungseintrag", "Einwilligungseinträge") if consent_ids else "",
        ]
        audit.log(
            Area.COMPLIANCE,
            "retention_delete",
            f"Aufbewahrungsfrist abgelaufen: {', '.join(part for part in parts if part)} gelöscht",
            actor=None,
            person_id=person_id,
        )


def run(today: date | None = None) -> dict[str, int]:
    """Abgelaufene Antworten und abgelöste Einwilligungen löschen; liefert die Zahl je Art."""
    today = today or timezone.localdate()
    persons: dict[int, _Person] = defaultdict(_Person)
    for pk, person_id, template_id, year, feature, given_at in Declaration.objects.values_list(
        "pk", "person_id", "version__template_id", "year", "version__template__feature", "given_at"
    ):
        persons[person_id].declarations.append((pk, template_id, year, feature, _local(given_at)))
    for pk, person_id, status, valid_until, rejected_at, feature, submitted_at in Proof.objects.values_list(
        "pk", "person_id", "status", "valid_until", "rejected_at", "version__template__feature", "submitted_at"
    ):
        rejected_on = _local(rejected_at) if rejected_at else None
        persons[person_id].proofs.append((pk, status, valid_until, rejected_on, feature, _local(submitted_at)))
    for pk, person_id, template_id, number, recorded_at in ConsentRecord.objects.values_list(
        "pk", "person_id", "version__template_id", "version__number", "recorded_at"
    ):
        persons[person_id].consents.append((pk, template_id, number, recorded_at))
    result = {"declarations": 0, "proofs": 0, "police_notes": 0, "consents": 0}
    if not persons:
        return result
    active = audience.trainer_ids(None, today)
    recorded = dict(TrainerActivity.objects.values_list("person_id", "last_active_on"))
    since = catalog.content_since(Template.objects.filter(kind=Kind.CONSENT))
    for person_id, rows in persons.items():
        end = _activity_end(person_id, rows, active, recorded)
        declaration_ids = _due_declarations(rows, end, today)
        plain, police = _due_proofs(rows, end, today)
        consent_ids = _due_consents(rows, since, today)
        if not (declaration_ids or plain or police or consent_ids):
            continue
        _delete(person_id, declaration_ids, plain + police, len(police), consent_ids)
        result["consents"] += len(consent_ids)
        result["declarations"] += len(declaration_ids)
        result["proofs"] += len(plain)
        result["police_notes"] += len(police)
    return result


def daily() -> None:
    """Tagesjob (nach ``audience.record_activity`` angemeldet)."""
    run()
