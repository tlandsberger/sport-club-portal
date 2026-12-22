"""Zielgruppen: Wer passt zu einem Termin?

Grundkreis: bei einer Abteilungsveranstaltung die aktiven Mitglieder der Abteilung am Tag des Termins, bei einer
Vereinsveranstaltung die aktiven Vereinsmitglieder. Ohne Zielgruppe passt der ganze Grundkreis; sonst muss eine
Zielgruppe passen (ODER), innerhalb einer Zielgruppe alle Kriterien (UND). Fehlt ein Wert (Geburtsdatum, Geschlecht,
Feldwert), passt die Person „vielleicht“.

Abteilungsfelder zählen nur bei Abteilungsveranstaltungen und nur, solange das Feld aktiv ist, zur veranstaltenden
Abteilung gehört und eine Art hat, die sich als Kriterium eignet. Gelöschte Auswahlwerte zählen nicht.

Gäste (Spec 6.11): Bei „Gäste willkommen“ passen Personen mit der Rolle Gast beim Veranstalter auch ohne
Mitgliedschaft; für sie gelten nur Alter, Geschlecht und Abteilungsfelder, nicht der Grundkreis und nicht das Kriterium
„Abteilungen“ von Vereinsveranstaltungen.

Für Listen lädt ``MatchContext.build`` alles Nötige mit einer festen Zahl Abfragen; ``match`` braucht dann keine.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import IntEnum
from typing import Any

from django.db.models import Prefetch
from django.utils import timezone

from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    FieldType,
    Gender,
    Person,
    RoleAssignment,
    RoleKind,
)
from portal.people.services import active_members

from .models import Criteria, Event, Occurrence, OccurrenceTargetGroup, TargetGroup

# Feldarten, die sich als Kriterium eignen (Text und Datum nicht).
CRITERIA_TYPES = (FieldType.NUMBER, FieldType.CHOICE, FieldType.MULTI_CHOICE, FieldType.BOOLEAN)


MISSING_SELF, MISSING_OTHER = "self", "other"


class Match(IntEnum):
    NO = 0
    MAYBE = 1
    YES = 2


def occurrence_day(occurrence: Occurrence) -> date:
    """Tag des Termins in Ortszeit."""
    return timezone.localtime(occurrence.starts_at).date()


def _active(joined_on: date, left_on: date | None, day: date) -> bool:
    return joined_on <= day and (left_on is None or left_on >= day)


@dataclass(frozen=True)
class Group:
    """Eine Zielgruppe mit vorab geladenen Abteilungen."""

    criteria: Criteria
    departments: frozenset[int]


@dataclass
class MatchContext:
    """Vorab geladene Daten für ``match``; aufbauen mit ``build``."""

    events: dict[int, Event] = field(default_factory=dict)
    club: dict[int, list[tuple[date, date | None]]] = field(default_factory=dict)
    memberships: dict[int, list[tuple[int, date, date | None]]] = field(default_factory=dict)
    profiles: dict[tuple[int, int], dict[str, Any]] = field(default_factory=dict)
    # Aktive, als Kriterium nutzbare Felder je ID und die IDs ihrer Auswahlwerte.
    fields: dict[int, FieldDefinition] = field(default_factory=dict)
    options: dict[int, set[int]] = field(default_factory=dict)
    event_groups: dict[int, list[Group]] = field(default_factory=dict)
    occurrence_groups: dict[int, list[Group]] = field(default_factory=dict)
    # Veranstalter (Abteilungs-ID, ``None`` = Verein), bei denen die Person die Rolle Gast hat.
    guests: dict[int, set[int | None]] = field(default_factory=dict)

    @classmethod
    def build(cls, persons: Iterable[Person], occurrences: Iterable[Occurrence]) -> MatchContext:
        """Mitgliedschaften, Abteilungsprofile, Felder, Auswahlwerte und Zielgruppen in fester Zahl Abfragen."""
        person_ids = {person.pk for person in persons}
        occurrences = list(occurrences)
        event_ids = {occurrence.event_id for occurrence in occurrences}
        custom_ids = {occurrence.pk for occurrence in occurrences if occurrence.custom_target_groups}
        ctx = cls()
        ctx.events = {event.pk: event for event in Event.objects.filter(pk__in=event_ids)}
        departments = {event.department_id for event in ctx.events.values() if event.department_id}
        if any(event.guests_welcome for event in ctx.events.values()):
            for person_id, department_id in RoleAssignment.objects.filter(
                person_id__in=person_ids, kind=RoleKind.GUEST
            ).values_list("person_id", "department_id"):
                ctx.guests.setdefault(person_id, set()).add(department_id)
        for person_id, joined, left in ClubMembership.objects.filter(person_id__in=person_ids).values_list(
            "person_id", "joined_on", "left_on"
        ):
            ctx.club.setdefault(person_id, []).append((joined, left))
        for person_id, department_id, joined, left in DepartmentMembership.objects.filter(
            person_id__in=person_ids
        ).values_list("person_id", "department_id", "joined_on", "left_on"):
            ctx.memberships.setdefault(person_id, []).append((department_id, joined, left))
        if departments:
            for person_id, department_id, values in DepartmentProfile.objects.filter(
                person_id__in=person_ids, department_id__in=departments
            ).values_list("person_id", "department_id", "values"):
                ctx.profiles[(person_id, department_id)] = values if isinstance(values, dict) else {}
            usable = FieldDefinition.objects.filter(
                department_id__in=departments, is_active=True, type__in=CRITERIA_TYPES
            ).prefetch_related("options")
            for definition in usable:
                ctx.fields[definition.pk] = definition
                ctx.options[definition.pk] = {option.pk for option in definition.options.all()}
        departments_of = Prefetch("departments", to_attr="_department_list")
        for target_group in TargetGroup.objects.filter(event_id__in=event_ids).prefetch_related(departments_of):
            ctx.event_groups.setdefault(target_group.event_id, []).append(_group(target_group))
        if custom_ids:
            own = OccurrenceTargetGroup.objects.filter(occurrence_id__in=custom_ids).prefetch_related(departments_of)
            for own_group in own:
                ctx.occurrence_groups.setdefault(own_group.occurrence_id, []).append(_group(own_group))
        for pk in custom_ids:
            ctx.occurrence_groups.setdefault(pk, [])
        return ctx

    def groups(self, occurrence: Occurrence) -> list[Group]:
        if occurrence.custom_target_groups:
            return self.occurrence_groups.get(occurrence.pk, [])
        return self.event_groups.get(occurrence.event_id, [])


def _group(criteria: Criteria) -> Group:
    return Group(criteria, frozenset(item.pk for item in getattr(criteria, "_department_list", [])))


def target_groups(occurrence: Occurrence) -> list[Criteria]:
    """Die geltenden Zielgruppen: eigene des Termins, sonst die der Veranstaltung."""
    if occurrence.custom_target_groups:
        return list(occurrence.target_groups.prefetch_related("departments"))
    return list(TargetGroup.objects.filter(event_id=occurrence.event_id).prefetch_related("departments"))


def _in_department(ctx: MatchContext, person: Person, departments: Iterable[int], day: date) -> bool:
    wanted = set(departments)
    return any(
        department_id in wanted and _active(joined, left, day)
        for department_id, joined, left in ctx.memberships.get(person.pk, [])
    )


def in_base_circle(occurrence: Occurrence, person: Person, ctx: MatchContext) -> bool:
    """Aktives Mitglied der veranstaltenden Abteilung bzw. aktives Vereinsmitglied am Tag des Termins."""
    day = occurrence_day(occurrence)
    department_id = ctx.events[occurrence.event_id].department_id
    if department_id is None:
        return any(_active(joined, left, day) for joined, left in ctx.club.get(person.pk, []))
    return _in_department(ctx, person, [department_id], day)


def is_welcome_guest(occurrence: Occurrence, person: Person, ctx: MatchContext) -> bool:
    """Gast des Veranstalters bei einer Veranstaltung mit „Gäste willkommen“?"""
    event = ctx.events[occurrence.event_id]
    return event.guests_welcome and event.department_id in ctx.guests.get(person.pk, set())


def _number(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        number = Decimal(str(raw).strip().replace(",", "."))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _field_match(definition: FieldDefinition, rule: Any, value: Any, options: set[int]) -> Match | None:
    """Ergebnis eines Feldkriteriums; ``None``, wenn das Kriterium nicht (mehr) passt und deshalb nicht zählt."""
    if not isinstance(rule, dict):
        return None
    kind = definition.type
    if kind == FieldType.NUMBER:
        low, high = _number(rule.get("min")), _number(rule.get("max"))
        if low is None and high is None:
            return None
        number = _number(value)
        if number is None:
            return Match.MAYBE
        return Match.YES if (low is None or number >= low) and (high is None or number <= high) else Match.NO
    if kind in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
        wanted = {pk for pk in rule.get("options") or [] if isinstance(pk, int) and pk in options}
        if not wanted:
            return None
        stored = value if isinstance(value, list) else [value]
        present = {pk for pk in stored if isinstance(pk, int) and not isinstance(pk, bool) and pk in options}
        if not present:
            return Match.MAYBE  # leer oder nur gelöschte Werte
        return Match.YES if present & wanted else Match.NO
    if kind == FieldType.BOOLEAN:
        expected = rule.get("value")
        if not isinstance(expected, bool):
            return None
        if not isinstance(value, bool):
            return Match.MAYBE
        return Match.YES if value is expected else Match.NO
    return None


def _group_match(
    group: Group, occurrence: Occurrence, person: Person, ctx: MatchContext, *, guest: bool = False
) -> Match:
    criteria = group.criteria
    day = occurrence_day(occurrence)
    department_id = ctx.events[occurrence.event_id].department_id
    result = Match.YES
    if criteria.min_age is not None or criteria.max_age is not None:
        if person.birth_date is None:
            result = Match.MAYBE
        else:
            age = day.year - person.birth_date.year
            if (criteria.min_age is not None and age < criteria.min_age) or (
                criteria.max_age is not None and age > criteria.max_age
            ):
                return Match.NO
    if criteria.genders:
        if not person.gender:
            result = Match.MAYBE
        elif person.gender not in criteria.genders:
            return Match.NO
    if department_id is None:
        if group.departments and not guest and not _in_department(ctx, person, group.departments, day):
            return Match.NO
        return result
    profile = ctx.profiles.get((person.pk, department_id), {})
    for key, rule in (criteria.field_criteria or {}).items():
        definition = ctx.fields.get(int(key)) if str(key).isdigit() else None
        if definition is None or definition.department_id != department_id:
            continue
        found = _field_match(definition, rule, profile.get(definition.key), ctx.options.get(definition.pk, set()))
        if found == Match.NO:
            return Match.NO
        if found == Match.MAYBE:
            result = Match.MAYBE
    return result


def match(occurrence: Occurrence, person: Person, ctx: MatchContext | None = None) -> Match:
    """Passt die Person zum Termin? Ohne ``ctx`` wird ein Kontext nur für diese beiden gebaut."""
    if ctx is None:
        ctx = MatchContext.build([person], [occurrence])
    guest = False
    if not in_base_circle(occurrence, person, ctx):
        if not is_welcome_guest(occurrence, person, ctx):
            return Match.NO
        guest = True
    groups = ctx.groups(occurrence)
    if not groups:
        return Match.YES
    return max(_group_match(group, occurrence, person, ctx, guest=guest) for group in groups)


def self_fixable(occurrence: Occurrence, person: Person, ctx: MatchContext) -> bool:
    """Bei „vielleicht“: Fehlt in einer Zielgruppe, die vielleicht passt, der Wert eines Abteilungsfelds, das die
    Person und ihre Vertreter unter „Meine Daten“ selbst pflegen dürfen (``self_editable``)? Geburtsdatum und
    Geschlecht pflegt der Verein."""
    department_id = ctx.events[occurrence.event_id].department_id
    if department_id is None:
        return False
    profile = ctx.profiles.get((person.pk, department_id), {})
    guest = not in_base_circle(occurrence, person, ctx) and is_welcome_guest(occurrence, person, ctx)
    for group in ctx.groups(occurrence):
        if _group_match(group, occurrence, person, ctx, guest=guest) != Match.MAYBE:
            continue
        for key, rule in (group.criteria.field_criteria or {}).items():
            definition = ctx.fields.get(int(key)) if str(key).isdigit() else None
            if definition is None or definition.department_id != department_id or not definition.self_editable:
                continue
            options = ctx.options.get(definition.pk, set())
            if _field_match(definition, rule, profile.get(definition.key), options) == Match.MAYBE:
                return True
    return False


def missing_value(occurrence: Occurrence, person: Person, ctx: MatchContext | None = None) -> str:
    """Hinweis bei „vielleicht passend“ (Spec 6.5): ``self`` (selbst unter „Meine Daten“ nachtragen), ``other``
    (pflegt der Veranstalter bzw. Verein), sonst leer."""
    if ctx is None:
        ctx = MatchContext.build([person], [occurrence])
    if match(occurrence, person, ctx) != Match.MAYBE:
        return ""
    return MISSING_SELF if self_fixable(occurrence, person, ctx) else MISSING_OTHER


def base_circle(occurrence: Occurrence) -> Any:
    """Personen des Grundkreises am Tag des Termins (Abfrage)."""
    day = occurrence_day(occurrence)
    department_id = occurrence.event.department_id
    if department_id is None:
        ids = active_members(clubwide=True, on=day)
    else:
        ids = active_members(clubwide=False, departments=[department_id], on=day)
    return Person.objects.filter(pk__in=ids)


def matching_persons(occurrence: Occurrence) -> list[tuple[Person, Match]]:
    """Für die Leitung („Wer passt?“): Personen, die passen oder vielleicht passen, nach Namen."""
    persons = list(base_circle(occurrence).order_by("last_name", "first_name", "pk"))
    ctx = MatchContext.build(persons, [occurrence])
    result = [(person, match(occurrence, person, ctx)) for person in persons]
    return [(person, found) for person, found in result if found != Match.NO]


# Prüfen und Beschreiben


def valid_rule(definition: FieldDefinition, rule: Any, options: set[int]) -> bool:
    """Passt das Kriterium in Form und Werten zum Feld?"""
    if not isinstance(rule, dict):
        return False
    kind = definition.type
    if kind == FieldType.NUMBER:
        ends = [rule.get("min"), rule.get("max")]
        if set(rule) - {"min", "max"} or any(end is not None and _number(end) is None for end in ends):
            return False
        return any(end is not None for end in ends)
    if kind in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
        chosen = rule.get("options")
        return (
            set(rule) == {"options"}
            and isinstance(chosen, list)
            and bool(chosen)
            and all(isinstance(pk, int) and not isinstance(pk, bool) and pk in options for pk in chosen)
        )
    if kind == FieldType.BOOLEAN:
        return set(rule) == {"value"} and isinstance(rule["value"], bool)
    return False


def gender_text(genders: Iterable[str]) -> str:
    labels = dict(Gender.choices)
    return ", ".join(str(labels.get(value, value)) for value in genders or [])


def _german(number: Decimal) -> str:
    return format(number.normalize(), "f").replace(".", ",")


def _rule_text(definition: FieldDefinition, rule: Any, options: dict[int, str]) -> str:
    if not isinstance(rule, dict):
        return "ungültig"
    if definition.type == FieldType.NUMBER:
        low, high = _number(rule.get("min")), _number(rule.get("max"))
        unit = f" {definition.unit}" if definition.unit else ""
        if low is not None and high is not None:
            return f"{_german(low)}–{_german(high)}{unit}"
        if low is not None:
            return f"ab {_german(low)}{unit}"
        if high is not None:
            return f"bis {_german(high)}{unit}"
        return "ungültig"
    if definition.type in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
        chosen = [pk for pk in rule.get("options") or [] if pk in options]
        return " oder ".join(options[pk] for pk in chosen) if chosen else "nur gelöschte Werte"
    if definition.type == FieldType.BOOLEAN and isinstance(rule.get("value"), bool):
        return "Ja" if rule["value"] else "Nein"
    return "ungültig"


def _field_ids(criteria: dict[str, Any] | None) -> set[int]:
    return {int(key) for key in criteria or {} if str(key).isdigit()}


def load_definitions(field_ids: Iterable[int]) -> dict[int, FieldDefinition]:
    """Felder mit Auswahlwerten in zwei Abfragen, für ``field_texts``/``describe``."""
    return {item.pk: item for item in FieldDefinition.objects.filter(pk__in=field_ids).prefetch_related("options")}


def field_texts(
    criteria: dict[str, Any] | None, definitions: dict[int, FieldDefinition] | None = None
) -> list[tuple[str, str, str]]:
    """Schlüssel, Bezeichnung und lesbare Form jedes Feldkriteriums; nicht (mehr) wirksame sind markiert.
    ``definitions`` (aus ``load_definitions``) spart die Abfragen."""
    criteria = criteria or {}
    if definitions is None:
        definitions = load_definitions(_field_ids(criteria))
    result = []
    for key, rule in criteria.items():
        definition = definitions.get(int(key)) if str(key).isdigit() else None
        if definition is None:
            result.append((str(key), "Gelöschtes Feld", "wird ignoriert"))
            continue
        options = {option.pk: option.label for option in definition.options.all()}
        text = _rule_text(definition, rule, options) if definition.type in CRITERIA_TYPES else "wird ignoriert"
        if not definition.is_active:
            text = f"{text} (Feld inaktiv, wird ignoriert)"
        result.append((str(key), definition.label, text))
    return result


def field_label(key: str) -> str:
    definition = FieldDefinition.objects.filter(pk=int(key)).first() if key.isdigit() else None
    return definition.label if definition else f"Gelöschtes Feld {key}"


def describe(criteria: Criteria, definitions: dict[int, FieldDefinition] | None = None) -> list[str]:
    """Die Kriterien in Worten für die Anzeige; leer heißt: der ganze Grundkreis. Abteilungen vorab laden
    (``prefetch_related("departments")``), sonst eine Abfrage je Zielgruppe."""
    parts = []
    low, high = criteria.min_age, criteria.max_age
    if low is not None and high is not None:
        parts.append(f"{low} Jahre" if low == high else f"{low}–{high} Jahre")
    elif low is not None:
        parts.append(f"ab {low} Jahren")
    elif high is not None:
        parts.append(f"bis {high} Jahre")
    if criteria.genders:
        parts.append(gender_text(criteria.genders))
    if criteria.pk:
        names = [str(item) for item in criteria.departments.all()]
        if names:
            parts.append(f"Abteilung {' oder '.join(names)}")
    parts += [f"{label}: {text}" for _key, label, text in field_texts(criteria.field_criteria, definitions)]
    return parts


def describe_all(groups: Iterable[Criteria]) -> list[tuple[Criteria, list[str]]]:
    """``describe`` für viele Zielgruppen; die Felder werden einmal für alle geladen."""
    groups = list(groups)
    definitions = load_definitions(set().union(*(_field_ids(group.field_criteria) for group in groups)))
    return [(group, describe(group, definitions)) for group in groups]
