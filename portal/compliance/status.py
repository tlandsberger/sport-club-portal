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


def for_person(person: Person, today: date | None = None) -> list[Entry]:
    """Alles, was von der Person verlangt wird, mit Stand; feste Zahl Abfragen."""
    today = today or timezone.localdate()
    organizers = audience.organizers_of(today, [person.pk]).get(person.pk, set())
    pairs = [
        (template, person)
        for template in _demanding()
        if Audience.TRAINERS in template.audience and audience.is_among(organizers, template.department_id)
    ]
    return _entries(pairs, today)


def for_template(template: Template, today: date | None = None) -> list[Entry]:
    """Alle Personen, an die sich die Vorlage richtet, mit Stand (nach Namen); feste Zahl Abfragen."""
    today = today or timezone.localdate()
    if not _demanding().filter(pk=template.pk).exists():
        return []
    persons = Person.objects.filter(pk__in=audience.persons_for(template, today))
    return _entries([(template, person) for person in persons], today)
