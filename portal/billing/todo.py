"""Aufgaben der Abrechnung für „Zu tun“ (``portal.core.todo``, Spec 5.5): Stunden bestätigen und Abrechnungen
einreichen (je Person der Familie) sowie Abrechnungen freigeben (je Veranstalter, nur Leiter)."""

from __future__ import annotations

from collections.abc import Iterator

from django.urls import reverse
from django.utils import timezone

from portal.club.models import Department
from portal.core import areas
from portal.core.areas import Viewer
from portal.core.todo import Todo, count_text, personal_label
from portal.events import family, trainers

from . import rights, services
from .formats import month_text


def hours(viewer: Viewer) -> Iterator[Todo]:
    """„Stunden bestätigen“ je Person: vergangene, unbestätigte Einsätze mit abrechnungsrelevanter Funktion."""
    pending = trainers.open_confirmations(viewer.user)
    if not pending:
        return
    counts: dict[int, int] = {}
    for row in pending:
        counts[row.person_id] = counts.get(row.person_id, 0) + 1
    names = family.names(viewer)
    url = reverse("my_claims")
    for person in family.persons(viewer):
        if count := counts.get(person.pk):
            text = count_text(count, "Stunden für 1 Termin bestätigen", "Stunden für {count} Termine bestätigen")
            yield Todo(text, personal_label(viewer, names, person.pk), url)


def submissions(viewer: Viewer) -> Iterator[Todo]:
    """„Abrechnung einreichen“ je Person: abgeschlossene Monate mit bestätigten, nicht eingereichten Stunden, die sich
    heute einreichen lassen (fehlt eine Bestätigung, ist das „Stunden bestätigen“; fehlt ein Satz, kann die Person
    nichts tun), mit der nächsten Frist, wenn der Verein eine eingestellt hat; liegt sie zurück, „Frist abgelaufen“."""
    persons = family.persons(viewer)
    found = services.open_months([person.pk for person in persons], submittable=True)
    if not found:
        return
    club = services.current_club()
    names = family.names(viewer)
    url = reverse("my_claims")
    today = timezone.localdate()
    for person in persons:
        months = found.get(person.pk)
        if not months:
            continue
        deadlines = [services.deadline(month, club) for _, month in months] if club is not None else []
        due = min((day for day in deadlines if day is not None), default=None)
        if len(months) == 1:
            text = f"Abrechnung {month_text(months[0][1])} einreichen"
            hint = f"Frist {due:%d.%m.%Y}" if due else ""
        else:
            text = f"{len(months)} Abrechnungen einreichen"
            hint = f"nächste Frist {due:%d.%m.%Y}" if due else ""
        if due is not None and due < today:
            hint = "Frist abgelaufen"
        text += f" ({hint})" if hint else ""
        yield Todo(text, personal_label(viewer, names, person.pk), url)


def approvals(viewer: Viewer) -> Iterator[Todo]:
    """„Abrechnungen freigeben“ je Veranstalter, im Bereich der Abteilung bzw. im Verein mit Filter (Leiter, nie
    Administratoren)."""
    counts = rights.decidable_counts(viewer.user, viewer.offices)
    if not counts:
        return
    departments = Department.objects.in_bulk([pk for pk in counts if pk is not None])
    for department_id, count in sorted(counts.items(), key=lambda item: _order(item[0], departments)):
        department = departments.get(department_id) if department_id is not None else None
        url, scope = areas.area_link(viewer, "billing_claims", department_id)
        text = count_text(count, "Abrechnung freigeben", "{count} Abrechnungen freigeben")
        organizer = areas.CLUB_SCOPE if department_id is None else str(department_id)
        yield Todo(text, areas.organizer_label(department), url, scope, organizer)


def _order(department_id: int | None, departments: dict[int, Department]) -> tuple[bool, int, str]:
    """Verein zuerst, dann die Abteilungen in der Sortierung des Vereins."""
    department = departments.get(department_id) if department_id is not None else None
    return department is not None, department.position if department else 0, department.name if department else ""
