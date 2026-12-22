"""Prüfansicht (Spec 5.3): je Veranstalter und Monat alle eingereichten und freigegebenen Zeilen über alle
Übungsleiter, nach Termin gruppiert, mit Markierungen für Unplausibles. Eine Abfrage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from portal.club.models import Department
from portal.events.models import Occurrence

from .models import LOCKING_STATUSES, Claim, ClaimLine

CANCELLED = "cancelled"
TOO_LONG = "too_long"
DUPLICATE_FUNCTION = "duplicate_function"
DIFFERENT_MINUTES = "different_minutes"

FLAG_LABELS = {
    CANCELLED: "Termin abgesagt",
    TOO_LONG: "mehr Minuten als der Termin dauert",
    DUPLICATE_FUNCTION: "mehrere Übungsleiter mit derselben Funktion",
    DIFFERENT_MINUTES: "unterschiedliche Dauern",
}


@dataclass
class ReviewLine:
    line: ClaimLine
    claim: Claim
    too_long: bool = False


@dataclass
class ReviewGroup:
    """Ein Termin. ``occurrence`` ist leer, wenn die Teilnahme der Zeile nicht mehr besteht (Sicherheitsnetz, Ruling
    R14); Titel und Zeit stammen dann aus dem Schnappschuss."""

    occurrence: Occurrence | None
    title: str
    starts_at: datetime
    ends_at: datetime
    lines: list[ReviewLine] = field(default_factory=list)
    flags: set[str] = field(default_factory=set)

    @property
    def flag_labels(self) -> list[str]:
        return [label for flag, label in FLAG_LABELS.items() if flag in self.flags]


def _minutes(line: ClaimLine) -> int:
    """Dauer des Termins laut Schnappschuss in Minuten."""
    return int((line.ends_at - line.starts_at).total_seconds() // 60)


def _flags(group: ReviewGroup) -> set[str]:
    flags: set[str] = set()
    if group.occurrence is not None and group.occurrence.cancelled_at is not None:
        flags.add(CANCELLED)
    if any(item.too_long for item in group.lines):
        flags.add(TOO_LONG)
    functions = [item.line.function_name for item in group.lines]
    if len(functions) != len(set(functions)):
        flags.add(DUPLICATE_FUNCTION)
    if len({item.line.minutes for item in group.lines}) > 1:
        flags.add(DIFFERENT_MINUTES)
    return flags


def review(department: Department | None, month: date) -> list[ReviewGroup]:
    """Gruppen je Termin (chronologisch) mit den Zeilen eingereichter und freigegebener Abrechnungen des Veranstalters
    im Monat und den Markierungen ``cancelled``, ``too_long``, ``duplicate_function`` und ``different_minutes``."""
    lines = (
        ClaimLine.objects.filter(
            claim__department=department, claim__month=month.replace(day=1), claim__status__in=LOCKING_STATUSES
        )
        .select_related("claim__person", "participation__occurrence__event")
        .order_by("starts_at", "participation__occurrence_id", "claim__person__last_name", "pk")
    )
    groups: dict[object, ReviewGroup] = {}
    for line in lines:
        occurrence = line.participation.occurrence if line.participation is not None else None
        key = occurrence.pk if occurrence is not None else (line.starts_at, line.event_title)
        if key not in groups:
            groups[key] = (
                ReviewGroup(occurrence, occurrence.event.title, occurrence.starts_at, occurrence.ends_at)
                if occurrence is not None
                else ReviewGroup(None, line.event_title, line.starts_at, line.ends_at)
            )
        group = groups[key]
        group.lines.append(ReviewLine(line=line, claim=line.claim, too_long=line.minutes > _minutes(line)))
    for group in groups.values():
        group.flags = _flags(group)
    return list(groups.values())
