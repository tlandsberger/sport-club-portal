"""Übersicht eines Veranstalters (Spec 5.6): je aktiver Vorlage die Zahlen und die Personen mit Stand. Wer die Seite
sieht, regelt ``rights.can_manage_templates``; Aktionen bekommen nur Prüfer (``rights.ReviewScope``), Administratoren
sehen nur."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department

from . import audience, rights, status
from .models import Template


@dataclass
class Counts:
    open: int = 0
    pending: int = 0
    expiring: int = 0
    valid: int = 0
    rejected: int = 0


@dataclass
class Line:
    entry: status.Entry
    may_record: bool


@dataclass
class Row:
    template: Template
    counts: Counts = field(default_factory=Counts)
    persons: list[Line] = field(default_factory=list)


def rows(user: Any, department: Department | None, today: date | None = None) -> list[Row]:
    """Aktive Vorlagen des Veranstalters nach Art und Namen; bei Abteilungen danach die Vereinsvorlagen, begrenzt auf
    die Übungsleiter der Abteilung (Ruling R14). Feste Zahl Abfragen."""
    today = today or timezone.localdate()
    wanted = Q(department=department)
    if department is not None:
        wanted |= Q(department__isnull=True)
    # Einwilligungen bekommen eine eigene Darstellung (Etappe 4b, Übersicht); bis dahin nur Erklärungen und Nachweise.
    templates = sorted(
        Template.objects.filter(wanted, is_active=True, kind__in=status.TRAINER_KINDS).order_by("kind", "name", "pk"),
        key=lambda template: department is not None and template.department_id is None,
    )
    found = {template.pk: Row(template) for template in templates}
    entries = status.for_templates(templates, today) if templates else []
    scope = rights.ReviewScope.of(user)
    if scope is not None and not scope.any:
        scope = None
    restricted = department is not None and any(t.department_id is None for t in templates)
    organizers = (
        audience.organizers_of(today, {e.person.pk for e in entries}) if entries and (scope or restricted) else {}
    )
    for entry in entries:
        if (
            department is not None
            and entry.template.department_id is None
            and department.pk not in organizers.get(entry.person.pk, set())
        ):
            continue
        row = found[entry.template.pk]
        setattr(row.counts, entry.state.value, getattr(row.counts, entry.state.value) + 1)
        may_record = scope is not None and scope.allows(
            entry.template, entry.person.pk, rights.organizers_in(organizers, entry.person.pk)
        )
        row.persons.append(Line(entry, may_record))
    return list(found.values())
