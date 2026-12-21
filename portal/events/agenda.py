"""Seite „Termine“, nächste Termine auf der Startseite und Favoriten (Spec 6.9).

Jeder kommende, sichtbare Termin erscheint einmal; darunter die eigenen Personen (selbst und vertretene), die ihn
selbst sehen (``visibility.person_sees``: aktives Mitglied des Veranstalters am Tag des Termins, Teilnahme oder
Übungsleiter des Veranstalters). Nur dort gibt es Stern und Favorit. „Meine Termine“ sind Termine, bei denen eine
Zeile passt, vielleicht passt, einen Favoriten oder eine Teilnahme hat; die übrigen sichtbaren stehen unter
„Weitere Termine“.

Die Abfragen sind fest: Ihre Zahl hängt weder von der Zahl der Termine noch der Personen ab.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from portal.club.models import Department
from portal.people.models import Person

from . import visibility
from .models import Event, EventFavorite, Occurrence
from .targeting import Match, MatchContext, match

CLUB = 0  # ``AgendaFilter.department`` für den Verein als Veranstalter
PERSONAL_LIMIT = 300  # eigene Termine, die höchstens berechnet werden
ENTRY_LIMIT = 100
MORE_LIMIT = 50
NEXT_LIMIT = 30  # eigene Termine, aus denen die Startseite die nächsten wählt

MATCH_LABELS = {Match.YES: "passt", Match.MAYBE: "vielleicht", Match.NO: "passt nicht"}


@dataclass(frozen=True)
class AgendaFilter:
    """``mine``: nur „Meine Termine“ oben, der Rest unter „Weitere Termine“; sonst alle oben. ``favorites``: nur
    Termine mit Favorit. ``department``: Abteilung (ID) oder ``CLUB``; ``event``: Veranstaltung (ID)."""

    mine: bool = True
    favorites: bool = False
    department: int | None = None
    event: int | None = None


@dataclass
class AgendaRow:
    """Eine eigene Person an einem Termin. ``status``, ``function`` und ``action`` füllen Teilnahme und
    Übungsleiter-Funktionen; bis dahin bleiben sie leer."""

    person: Person
    match: Match
    favorite: bool
    status: str = ""
    function: str = ""
    action: str = ""

    @property
    def match_label(self) -> str:
        return MATCH_LABELS[self.match]

    @property
    def relevant(self) -> bool:
        """Gehört der Termin für diese Person zu „Meine Termine“?"""
        return self.match != Match.NO or self.favorite or bool(self.status) or bool(self.function)


@dataclass
class AgendaEntry:
    """Ein Termin mit den Zeilen der eigenen Personen. ``inline``: Der Benutzer hat nur eine eigene Person, Status
    und Knopf stehen in der Zeile des Termins."""

    occurrence: Occurrence
    rows: list[AgendaRow] = field(default_factory=list)
    inline: bool = False

    @property
    def relevant(self) -> bool:
        return any(row.relevant for row in self.rows)

    @property
    def favorite(self) -> bool:
        return any(row.favorite for row in self.rows)


@dataclass
class Agenda:
    entries: list[AgendaEntry] = field(default_factory=list)
    more: list[AgendaEntry] = field(default_factory=list)
    # Veranstalter und Veranstaltungen mit kommenden sichtbaren Terminen (für die Filter); ``None`` = Verein.
    organizers: list[Department | None] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    persons: list[Person] = field(default_factory=list)
    truncated: bool = False


def _participations(persons: list[Person], occurrences: list[Occurrence]) -> dict[tuple[int, int], Any]:
    """Teilnahmen der eigenen Personen je (Person, Termin); ergänzt mit den Teilnahmen."""
    return {}


def _favorites(persons: list[Person]) -> set[tuple[int, int]]:
    return set(EventFavorite.objects.filter(person__in=persons).values_list("person_id", "event_id"))


def _rows(
    occurrence: Occurrence,
    persons: list[Person],
    ctx: MatchContext,
    favorites: set[tuple[int, int]],
    participations: dict[tuple[int, int], Any],
    trainers: dict[int, set[int | None]],
) -> list[AgendaRow]:
    """Zeilen der Personen, die den Termin selbst sehen (``visibility.person_sees``): Grundkreis, Teilnahme oder
    Übungsleiter des Veranstalters. Ein Favorit wirkt nur dort."""
    rows = []
    for person in persons:
        if not visibility.person_sees(occurrence, person, ctx, trainers, participations):
            continue
        favorite = (person.pk, occurrence.event_id) in favorites
        rows.append(AgendaRow(person, match(occurrence, person, ctx), favorite))
    return rows


def _organizers(events: list[Event]) -> list[Department | None]:
    departments = {event.department_id: event.department for event in events}
    club: list[Department | None] = [None] if None in departments else []
    found = [department for department in departments.values() if department is not None]
    return club + sorted(found, key=lambda item: (item.position, item.name, item.pk))


def _build(user: Any, flt: AgendaFilter, *, personal_limit: int, more_limit: int, filters: bool = True) -> Agenda:
    """``filters``: auch Veranstalter und Veranstaltungen für die Filter laden (nicht für die Startseite)."""
    persons = visibility.own_persons(user)
    if not persons:
        return Agenda()
    upcoming = visibility.visible_occurrences(user).filter(ends_at__gt=timezone.now())
    result = Agenda(persons=persons)
    if filters:
        result.events = list(
            Event.objects.filter(pk__in=upcoming.values("event_id"))
            .select_related("department")
            .order_by("title", "pk")
        )
        result.organizers = _organizers(result.events)
    if flt.department == CLUB:
        upcoming = upcoming.filter(event__department__isnull=True)
    elif flt.department is not None:
        upcoming = upcoming.filter(event__department_id=flt.department)
    if flt.event is not None:
        upcoming = upcoming.filter(event_id=flt.event)
    favorites = _favorites(persons)
    favorite_events = {event_id for _person_id, event_id in favorites}
    if flt.favorites:
        upcoming = upcoming.filter(event_id__in=favorite_events)
    upcoming = upcoming.select_related("event__department").order_by("starts_at", "pk")
    personal_q = visibility.personal_q(persons[0]) | Q(event_id__in=favorite_events)
    personal = list(upcoming.filter(personal_q)[:personal_limit])
    rest: list[Occurrence] = []
    if more_limit and not flt.favorites:
        rest = list(upcoming.exclude(pk__in=upcoming.filter(personal_q).values("pk"))[:more_limit])
    ctx = MatchContext.build(persons, personal + rest)
    participations = _participations(persons, personal + rest)
    trainers = visibility.trainer_scopes(persons)
    inline = len(persons) == 1
    entries = [
        AgendaEntry(occurrence, _rows(occurrence, persons, ctx, favorites, participations, trainers), inline)
        for occurrence in personal + rest
    ]
    result.truncated = len(personal) >= personal_limit or (bool(more_limit) and len(rest) >= more_limit)
    if flt.favorites:
        shown, more = [entry for entry in entries if entry.favorite], []
    elif flt.mine:
        shown = [entry for entry in entries if entry.relevant]
        more = _sorted([entry for entry in entries if not entry.relevant])
    else:
        shown, more = _sorted(entries), []
    if len(shown) > ENTRY_LIMIT or (more_limit and len(more) > more_limit):
        result.truncated = True
    result.entries, result.more = shown[:ENTRY_LIMIT], more[:more_limit]
    return result


def _sorted(entries: list[AgendaEntry]) -> list[AgendaEntry]:
    return sorted(entries, key=lambda entry: (entry.occurrence.starts_at, entry.occurrence.pk))


def agenda(user: Any, flt: AgendaFilter) -> Agenda:
    """Die Seite „Termine“ mit kommenden, sichtbaren Terminen."""
    return _build(user, flt, personal_limit=PERSONAL_LIMIT, more_limit=MORE_LIMIT)


def next_entries(user: Any, count: int = 3) -> list[AgendaEntry]:
    """Die nächsten Einträge aus „Meine Termine“ für die Startseite."""
    return _build(user, AgendaFilter(), personal_limit=NEXT_LIMIT, more_limit=0, filters=False).entries[:count]


def occurrence_rows(user: Any, occurrence: Occurrence) -> list[AgendaRow]:
    """Zeilen der eigenen Personen für die Termin-Seite (wie in „Termine“); ``occurrence.event.department`` vorab
    laden."""
    persons = visibility.own_persons(user)
    if not persons:
        return []
    ctx = MatchContext.build(persons, [occurrence])
    participations = _participations(persons, [occurrence])
    trainers = visibility.trainer_scopes(persons)
    return _rows(occurrence, persons, ctx, _favorites(persons), participations, trainers)


def set_favorite(person: Person, event: Event, on: bool, by: Any) -> None:
    """Favorit setzen oder entfernen; nur für eigene Personen und Veranstaltungen, die die Person selbst sieht
    (``visibility.person_q``: mindestens ein Termin), sonst 404. Ohne Protokoll: eine Vorliebe, keine Vereinsdaten."""
    if person.pk not in {item.pk for item in visibility.own_persons(by)}:
        raise Http404
    if not visibility.person_occurrences(person).filter(event=event).exists():
        raise Http404
    if not on:
        EventFavorite.objects.filter(person=person, event=event).delete()
        return
    try:
        with transaction.atomic():
            EventFavorite.objects.get_or_create(person=person, event=event)
    except IntegrityError:  # gleichzeitig gesetzt
        pass
