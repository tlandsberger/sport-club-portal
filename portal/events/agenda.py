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
from django.db.models import F, Q
from django.http import Http404
from django.utils import timezone

from portal.club.models import Department
from portal.people import services as people_services
from portal.people.models import ClubMembership, DepartmentMembership, Person

from . import registration, visibility
from .models import (
    INACTIVE_STATUSES,
    Event,
    EventFavorite,
    EventQuestion,
    Occurrence,
    Participation,
)
from .targeting import MISSING_OTHER, MISSING_SELF, Match, MatchContext, match, self_fixable

CLUB = 0  # ``AgendaFilter.department`` für den Verein als Veranstalter
PERSONAL_LIMIT = 300  # eigene Termine, die höchstens berechnet werden
ENTRY_LIMIT = 100
MORE_LIMIT = 50
NEXT_LIMIT = 30  # eigene Termine, aus denen die Startseite die nächsten wählt

MATCH_LABELS = {Match.YES: "passt", Match.MAYBE: "vielleicht", Match.NO: "passt nicht"}


@dataclass(frozen=True)
class AgendaFilter:
    """``mine``: nur „Meine Termine“ oben, der Rest unter „Weitere Termine“; sonst alle oben. ``favorites``: nur
    Termine mit Favorit. ``department``: Abteilung (ID) oder ``CLUB``; ``event``: Veranstaltung (ID); ``person``:
    nur Termine und Zeilen dieser Person der Familie (ID aus ``Agenda.family``, sonst alle)."""

    mine: bool = True
    favorites: bool = False
    department: int | None = None
    event: int | None = None
    person: int | None = None


@dataclass
class AgendaRow:
    """Eine eigene Person an einem Termin. ``status``: „angemeldet“ oder „Warteliste“; ``function``: Funktion als
    Übungsleiter; ``action``: ``register`` (Anmelden), ``unregister`` (Abmelden), ``leader_only`` („Nur durch Übungs-
    oder Abteilungsleitung“) oder leer. ``needs_answers``: Die Veranstaltung fragt bei der Anmeldung etwas ab.
    ``missing``: Bei „vielleicht“ fehlt ein Wert, ``self`` (selbst unter „Meine Daten“ nachtragen) oder ``other``.
    ``name``: kurzer Name in der Familie (``people.services.family_names``), ohne Familie der ganze Name; ``named``:
    Knöpfe nennen die Person (die Familie hat mehr als eine Person, Spec 5.3)."""

    person: Person
    match: Match
    favorite: bool
    status: str = ""
    function: str = ""
    action: str = ""
    needs_answers: bool = False
    missing: str = ""  # bei „vielleicht“: ``targeting.missing_value``
    name: str = ""
    named: bool = False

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
    # Leiste „Alle · <Name> …“ (Spec 5.3): Personen zum Eingrenzen, nur wenn jemand vertreten wird und es mindestens
    # zwei gibt; die eigene Person nur, wenn sie selbst in den Listen auftaucht. ``person``: die gewählte Person.
    family: list[Person] = field(default_factory=list)
    person: Person | None = None
    names: dict[int, str] = field(default_factory=dict)
    # Der Veranstalter-Filter, der gilt (``AgendaFilter.department``, ohne einen, den die Auswahl der Person nicht hat).
    department: int | None = None


def _participations(persons: list[Person], occurrences: list[Occurrence]) -> dict[tuple[int, int], Participation]:
    """Teilnahmen (jeder Status, für die Anzeige) der eigenen Personen je (Person, Termin), eine Abfrage. Für die
    Sichtbarkeit zählen nur nicht abgemeldete (``_rows``)."""
    if not persons or not occurrences:
        return {}
    rows = Participation.objects.filter(
        person__in=[person.pk for person in persons], occurrence__in=[item.pk for item in occurrences]
    ).select_related("function")
    return {(row.person_id, row.occurrence_id): row for row in rows}


def _asking(occurrences: list[Occurrence]) -> set[int]:
    """Veranstaltungen, die bei der Anmeldung etwas abfragen (eigene Fragen oder Abteilungsfelder), höchstens zwei
    Abfragen."""
    event_ids = {item.event_id for item in occurrences}
    if not event_ids:
        return set()
    asking = set(EventQuestion.objects.filter(event_id__in=event_ids).values_list("event_id", flat=True))
    rest = event_ids - asking
    if rest:
        through = Event.registration_fields.through
        asking |= set(
            through.objects.filter(
                event_id__in=rest,
                fielddefinition__is_active=True,
                fielddefinition__department_id=F("event__department_id"),
            ).values_list("event_id", flat=True)
        )
    return asking


def _favorites(persons: list[Person]) -> set[tuple[int, int]]:
    return set(EventFavorite.objects.filter(person__in=persons).values_list("person_id", "event_id"))


def _rows(
    occurrence: Occurrence,
    persons: list[Person],
    ctx: MatchContext,
    favorites: set[tuple[int, int]],
    participations: dict[tuple[int, int], Participation],
    trainers: dict[int, set[int | None]],
    asking: set[int] | None = None,
    names: dict[int, str] | None = None,
    named: bool = False,
) -> list[AgendaRow]:
    """Zeilen der Personen, die den Termin selbst sehen (``visibility.person_sees``): Grundkreis, Teilnahme oder
    Übungsleiter des Veranstalters. Ein Favorit wirkt nur dort. Status und Knopf je Person; ``names``/``named`` wie
    ``AgendaRow``."""
    rows = []
    now = timezone.now()
    active = {key for key, found in participations.items() if found.status not in INACTIVE_STATUSES}
    for person in persons:
        if not visibility.person_sees(occurrence, person, ctx, trainers, active):
            continue
        favorite = (person.pk, occurrence.event_id) in favorites
        row = AgendaRow(person, match(occurrence, person, ctx), favorite, named=named)
        # Kurzer Name nur in der Familie (zum Unterscheiden); allein der ganze Name wie bisher.
        row.name = ((names or {}).get(person.pk) if named else None) or person.display_name
        row.needs_answers = occurrence.event_id in (asking or set())
        if row.match == Match.MAYBE:
            row.missing = MISSING_SELF if self_fixable(occurrence, person, ctx) else MISSING_OTHER
        found = participations.get((person.pk, occurrence.pk))
        if found is not None and found.status not in INACTIVE_STATUSES:
            row.status = found.get_status_display()
            row.function = found.function.name if found.function else ""
            if found.function_id is None and registration.can_self_unregister(occurrence, now):
                row.action = "unregister"
        else:
            row.action = registration.can_self_register(occurrence, row.match, now)
        rows.append(row)
    return rows


def _organizers(events: list[Event]) -> list[Department | None]:
    departments = {event.department_id: event.department for event in events}
    club: list[Department | None] = [None] if None in departments else []
    found = [department for department in departments.values() if department is not None]
    return club + sorted(found, key=lambda item: (item.position, item.name, item.pk))


def _self_listed(own: Person, trainers: dict[int, set[int | None]]) -> bool:
    """Taucht die eigene Person selbst in den Listen auf: Mitglied im Verein oder einer Abteilung, heute oder künftig
    (Sichtbarkeit gilt am Tag des Termins), Übungsleiter oder mit einer Teilnahme an einem kommenden Termin? Sonst
    (Eltern ohne Mitgliedschaft) fehlt sie in der Leiste."""
    if own.pk in trainers:
        return True
    current = Q(left_on__isnull=True) | Q(left_on__gte=timezone.localdate())
    for model in (ClubMembership, DepartmentMembership):
        if model._default_manager.filter(current, person_id=own.pk).exists():
            return True
    return (
        Participation.objects.filter(person=own, occurrence__ends_at__gt=timezone.now())
        .exclude(status__in=INACTIVE_STATUSES)
        .exists()
    )


def _family(persons: list[Person], trainers: dict[int, set[int | None]]) -> list[Person]:
    """Personen der Leiste „Alle · <Name> …“: nur mit Vertretung und mindestens zwei Personen."""
    if len(persons) < 2:
        return []
    own, *represented = persons
    family = [own, *represented] if _self_listed(own, trainers) else represented
    return family if len(family) > 1 else []


def _build(user: Any, flt: AgendaFilter, *, personal_limit: int, more_limit: int, filters: bool = True) -> Agenda:
    """``filters``: auch Veranstalter und Veranstaltungen für die Filter laden und die Leiste der Familie bilden (nicht
    für die Startseite)."""
    persons = visibility.own_persons(user)
    if not persons:
        return Agenda()
    upcoming = visibility.visible_occurrences(user).filter(ends_at__gt=timezone.now())
    trainers = visibility.trainer_scopes(persons)
    result = Agenda(persons=persons, names=people_services.family_names(persons))
    named = len(persons) > 1
    row_persons = persons
    if filters:
        result.family = _family(persons, trainers)
        result.person = next((item for item in result.family if item.pk == flt.person), None)
    if result.person is not None:
        # Nur Termine, die die gewählte Person selbst sieht, und nur ihre Zeilen.
        row_persons = [result.person]
        upcoming = upcoming.filter(visibility.person_q([result.person.pk]))
    if filters:
        result.events = list(
            Event.objects.filter(pk__in=upcoming.values("event_id"))
            .select_related("department")
            .order_by("title", "pk")
        )
        result.organizers = _organizers(result.events)
    department = flt.department
    if result.person is not None and department is not None:
        # Nach dem Wechsel der Person: Ein Veranstalter, den ihre Auswahl nicht hat, wäre ein unsichtbarer Filter.
        offered = {CLUB if item is None else item.pk for item in result.organizers}
        department = department if department in offered else None
    result.department = department
    if department == CLUB:
        upcoming = upcoming.filter(event__department__isnull=True)
    elif department is not None:
        upcoming = upcoming.filter(event__department_id=department)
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
    ctx = MatchContext.build(row_persons, personal + rest)
    participations = _participations(row_persons, personal + rest)
    asking = _asking(personal + rest)
    inline = len(persons) == 1
    entries = [
        AgendaEntry(
            occurrence,
            _rows(occurrence, row_persons, ctx, favorites, participations, trainers, asking, result.names, named),
            inline,
        )
        for occurrence in personal + rest
    ]
    if result.person is not None:
        entries = [entry for entry in entries if entry.rows]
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
    asking = _asking([occurrence])
    names = people_services.family_names(persons)
    return _rows(
        occurrence, persons, ctx, _favorites(persons), participations, trainers, asking, names, len(persons) > 1
    )


def set_favorite(person: Person, event: Event, on: bool, by: Any) -> None:
    """Favorit setzen oder entfernen; nur für eigene Personen, sonst 404. Setzen nur bei Veranstaltungen, die die
    Person selbst sieht (``visibility.person_q``: mindestens ein Termin), sonst 404; Entfernen geht immer, auch wenn
    die Veranstaltung nicht mehr sichtbar ist. Ohne Protokoll: eine Vorliebe, keine Vereinsdaten."""
    if person.pk not in {item.pk for item in visibility.own_persons(by)}:
        raise Http404
    if not on:
        EventFavorite.objects.filter(person=person, event=event).delete()
        return
    if not visibility.person_occurrences(person).filter(event=event).exists():
        raise Http404
    try:
        with transaction.atomic():
            EventFavorite.objects.get_or_create(person=person, event=event)
    except IntegrityError:  # gleichzeitig gesetzt
        pass
