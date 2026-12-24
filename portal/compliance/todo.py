"""Aufgaben der Erklärungen, Nachweise und Einwilligungen für „Zu tun“ (``portal.core.todo``, Spec 5.5): Erklärung
fehlt, Nachweis fehlt oder läuft ab, Einwilligung zu entscheiden (je Person der Familie und Art, nur für Personen, für
die der Benutzer antwortet) sowie Nachweise prüfen (je Veranstalter, nur Leiter)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from django.urls import reverse
from django.utils import timezone

from portal.core import areas
from portal.core.areas import Viewer
from portal.core.todo import Todo, count_text, personal_label
from portal.events import family

from . import audience, declarations, proofs, status
from .models import Kind

MISSING = (status.State.OPEN, status.State.REJECTED)


@dataclass(frozen=True)
class _Group:
    """Eine Art von Aufgabe: Text für einen bzw. mehrere Einträge und die Seite für einen bzw. mehrere."""

    one: str  # mit {name}
    many: str  # mit {count}


DECLARATION_MISSING = _Group("Erklärung „{name}“ fehlt", "{count} Erklärungen fehlen")
PROOF_MISSING = _Group("Nachweis „{name}“ fehlt", "{count} Nachweise fehlen")
PROOF_EXPIRING = _Group("Nachweis „{name}“ läuft am {until} ab", "{count} Nachweise laufen ab")
CONSENT_OPEN = _Group("Einwilligung „{name}“ entscheiden", "Über {count} Einwilligungen entscheiden")


def _group_of(entry: status.Entry) -> _Group | None:
    kind = entry.template.kind
    if kind == Kind.DECLARATION and entry.state in MISSING:
        return DECLARATION_MISSING
    if kind == Kind.PROOF and entry.state in MISSING:
        return PROOF_MISSING
    if kind == Kind.PROOF and entry.state == status.State.EXPIRING:
        return PROOF_EXPIRING
    if kind == Kind.CONSENT and entry.state == status.State.OPEN:
        return CONSENT_OPEN
    return None


def _single_url(group: _Group, entry: status.Entry) -> str:
    template, person = entry.template, entry.person
    if group is CONSENT_OPEN:
        return reverse("compliance_consent", args=[person.pk, template.pk])
    name = "compliance_declaration" if group is DECLARATION_MISSING else "compliance_proof"
    return reverse(name, args=[template.pk, person.pk])


def _many_url(group: _Group, person_id: int) -> str:
    if group is CONSENT_OPEN:  # Einwilligungen stehen unter „Meine Daten“ der Person
        return f"{reverse('people:my_data')}?person={person_id}"
    return reverse("compliance_my_records")


def records(viewer: Viewer) -> Iterator[Todo]:
    """Fehlende und bald ablaufende Erklärungen und Nachweise sowie offene Einwilligungen (neu oder nach einer
    Änderung des Inhalts wieder offen) der eigenen und vertretenen Personen, für die der Benutzer antwortet
    (``declarations.answerers_of``). Eine Zeile je Person und Art."""
    persons = family.persons(viewer)
    if not persons:
        return
    entries = status.for_persons(persons)
    if not entries:
        return
    answerers = declarations.answerers_of(list(entries))
    names = family.names(viewer)
    order = (DECLARATION_MISSING, PROOF_MISSING, PROOF_EXPIRING, CONSENT_OPEN)
    for person in persons:
        if viewer.user not in answerers.get(person.pk, []):
            continue
        grouped: dict[_Group, list[status.Entry]] = {}
        for entry in entries.get(person.pk, []):
            if (group := _group_of(entry)) is not None:
                grouped.setdefault(group, []).append(entry)
        label = personal_label(viewer, names, person.pk)
        for group in order:
            found = grouped.get(group)
            if not found:
                continue
            if len(found) == 1:
                entry = found[0]
                until = f"{entry.valid_until:%d.%m.%Y}" if entry.valid_until else ""
                text = group.one.format(name=entry.template.name, until=until)
                yield Todo(text, label, _single_url(group, entry))
            else:
                yield Todo(group.many.format(count=len(found)), label, _many_url(group, person.pk))


def reviews(viewer: Viewer) -> Iterator[Todo]:
    """„Nachweise prüfen“ je Veranstalter, mit derselben Zahl wie die verlinkte Prüfliste (Leiter, nie
    Administratoren; ``proofs.review_list``), ohne die, die der Benutzer schon geprüft hat und die auf die zweite
    Person warten. Der Eintrag „Verein“ zählt die Vereinsvorlagen (Filter „Verein“); der Eintrag einer Abteilung, was
    ihre Prüfliste zeigt: ihre Vorlagen und Vereinsvorlagen ihrer Übungsleiter (Ruling R8, Überschneidung gewollt).
    Abteilungen stehen dort, wo es Nachweise zu ihren Vorlagen gibt (auch deaktivierte, ``proofs.review_organizers``),
    für Leiter ohne Verein auch dort, wo nur Vereinsvorlagen ihrer Übungsleiter warten – sonst fänden sie sie nicht."""
    offices = viewer.offices
    if not offices.club_head and not offices.heads:
        return
    items = [item for item in proofs.review_list(viewer.user) if not item.reviewed_by_me]
    if not items:
        return
    offered = proofs.review_organizers(viewer.user)
    offered_ids = {item.pk for item in offered if item is not None}
    club = None in offered
    own: dict[int | None, int] = {}  # Vereinsvorlagen beim Verein, sonst Vorlagen der Abteilung
    trained: dict[int, int] = {}  # Vereinsvorlagen in den Prüflisten der Abteilungen ihrer Übungsleiter
    club_items = [item for item in items if item.proof.version.template.department_id is None]
    trains: dict[int, set[int | None]] = {}
    if club_items:
        trains = audience.organizers_of(timezone.localdate(), {item.proof.person_id for item in club_items})
    for item in items:
        organizer = item.proof.version.template.department_id
        if organizer is not None:
            if organizer in offered_ids:
                own[organizer] = own.get(organizer, 0) + 1
            continue
        if club:
            own[None] = own.get(None, 0) + 1
        for department_id in trains.get(item.proof.person_id, set()):
            if department_id in offered_ids:
                trained[department_id] = trained.get(department_id, 0) + 1
    keys = set(own) | (set() if club else set(trained))
    departments = {item.pk: item for item in offered if item is not None}

    def order(key: int | None) -> tuple[bool, int, str]:
        department = departments.get(key) if key is not None else None
        return department is not None, department.position if department else 0, department.name if department else ""

    for organizer in sorted(keys, key=order):
        department = departments.get(organizer) if organizer is not None else None
        count = own.get(organizer, 0) + (trained.get(organizer, 0) if organizer is not None else 0)
        # Im Verein nur die Vereinsvorlagen (Filter „Verein“), so wie gezählt.
        query = f"{areas.FILTER_PARAM}={areas.CLUB_SCOPE}" if organizer is None else ""
        url, scope = areas.area_link(viewer, "compliance_review", organizer, query=query)
        text = count_text(count, "Nachweis prüfen", "{count} Nachweise prüfen")
        key = areas.CLUB_SCOPE if organizer is None else str(organizer)
        yield Todo(text, areas.organizer_label(department), url, scope, key)
