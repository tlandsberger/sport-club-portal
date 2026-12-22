"""Stand je Person und Vorlage. Erklärungen und Nachweise melden ihre Stände über ``register_answers`` an; ohne
Meldung ist alles offen. Verlangt wird nur, was eine aktive Vorlage mit mindestens einer Version eines aktiven
Veranstalters ist."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from portal.people.models import Person

from . import audience
from .models import Audience, Template, TemplateVersion


class State(StrEnum):
    OPEN = "open"
    PENDING = "pending"
    EXPIRING = "expiring"
    VALID = "valid"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Answer:
    """Stand, den eine Antwortart zu (Vorlage, Person) meldet; ``answer`` ist der Datensatz dazu."""

    state: State
    valid_until: date | None = None
    answer: Any = None


@dataclass(frozen=True)
class Entry:
    template: Template
    person: Person
    state: State
    valid_until: date | None = None
    answer: Any = None


AnswerSource = Callable[[Sequence[Template], Collection[int], date], Mapping[tuple[int, int], Answer]]
_sources: dict[str, AnswerSource] = {}


def register_answers(kind: str, func: AnswerSource) -> None:
    """Stände einer Art anmelden (in ``AppConfig.ready``): ``func(templates, person_ids, today)`` liefert gebündelt je
    (Vorlage, Person) einen ``Answer``; fehlende Paare sind offen. Erneutes Anmelden ersetzt."""
    _sources[kind] = func


def snapshot_answers() -> dict[str, AnswerSource]:
    return dict(_sources)


def restore_answers(sources: Mapping[str, AnswerSource]) -> None:
    _sources.clear()
    _sources.update(sources)


def _demanding() -> QuerySet[Template]:
    versions = TemplateVersion.objects.filter(template=OuterRef("pk"))
    return Template.objects.filter(
        Q(department__isnull=True) | Q(department__is_active=True), Exists(versions), is_active=True
    ).select_related("department")


def demands_from(persons: Callable[[], Collection[int]], kinds: Collection[str], today: date | None = None) -> bool:
    """Verlangt eine Vorlage der Arten etwas von einer der Personen? Feste Zahl Abfragen; ``persons`` wird erst
    aufgerufen, wenn es solche Vorlagen gibt (die Frage stellt jede Seite mit Menü)."""
    wanted = [
        template.department_id
        for template in _demanding().filter(kind__in=kinds)
        if Audience.TRAINERS in template.audience
    ]
    if not wanted:
        return False
    person_ids = persons()
    if not person_ids:
        return False
    found = audience.organizers_of(today or timezone.localdate(), person_ids).values()
    return any(audience.is_among(organizers, department) for organizers in found for department in wanted)


def _entries(pairs: Sequence[tuple[Template, Person]], today: date) -> list[Entry]:
    """Stände zu den Paaren; je Antwortart ein Aufruf."""
    answers: dict[tuple[int, int], Answer] = {}
    for kind, source in _sources.items():
        wanted = [(template, person) for template, person in pairs if template.kind == kind]
        if wanted:
            templates = list({template.pk: template for template, _ in wanted}.values())
            answers.update(source(templates, {person.pk for _, person in wanted}, today))
    open_answer = Answer(State.OPEN)
    entries = []
    for template, person in pairs:
        found = answers.get((template.pk, person.pk), open_answer)
        entries.append(Entry(template, person, found.state, found.valid_until, found.answer))
    return entries


def for_persons(persons: Sequence[Person], today: date | None = None) -> dict[int, list[Entry]]:
    """Je Person alles, was von ihr verlangt wird, mit Stand; feste Zahl Abfragen."""
    today = today or timezone.localdate()
    templates = list(_demanding())
    if not templates:
        return {}
    organizers = audience.organizers_of(today, [person.pk for person in persons])
    pairs = [
        (template, person)
        for person in persons
        for template in templates
        if Audience.TRAINERS in template.audience
        and audience.is_among(organizers.get(person.pk, set()), template.department_id)
    ]
    found: dict[int, list[Entry]] = {}
    for entry in _entries(pairs, today):
        found.setdefault(entry.person.pk, []).append(entry)
    return found


def for_person(person: Person, today: date | None = None) -> list[Entry]:
    """Wie ``for_persons`` für eine Person."""
    return for_persons([person], today).get(person.pk, [])


def for_templates(templates: Collection[Template] | None = None, today: date | None = None) -> list[Entry]:
    """Je Vorlage (ohne ``templates``: alle, die etwas verlangen) die Personen, an die sie sich richtet, mit Stand
    (nach Namen); feste Zahl Abfragen, unabhängig von der Zahl der Vorlagen und Personen."""
    today = today or timezone.localdate()
    found = _demanding()
    if templates is not None:
        found = found.filter(pk__in=[template.pk for template in templates])
    wanted = [template for template in found if Audience.TRAINERS in template.audience]
    if not wanted:
        return []
    organizers = audience.organizers_of(today)
    persons = list(Person.objects.filter(pk__in=organizers))
    pairs = [
        (template, person)
        for template in wanted
        for person in persons
        if audience.is_among(organizers[person.pk], template.department_id)
    ]
    return _entries(pairs, today)


def for_template(template: Template, today: date | None = None) -> list[Entry]:
    """Alle Personen, an die sich die Vorlage richtet, mit Stand (nach Namen); feste Zahl Abfragen."""
    return for_templates([template], today)
