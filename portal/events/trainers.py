"""Übungsleiter am Termin: Funktionen übernehmen und einteilen, Vertretungen, Stunden bestätigen (Spec 6.3, 6.6, 6.7).

- **Funktionen übernehmen** darf nur, wer Übungsleiter des Veranstalters ist (``rights.is_trainer_for``) und einen
  aktiven, eingerichteten Benutzer hat (``accounts.services.is_set_up``, Ruling R17); die Funktion muss aktiv sein, dem
  Veranstalter gehören und für die Art der Veranstaltung angeboten werden. Das gilt beim Selbsteintragen, Einteilen,
  Übertragen, Vertreten und für fest eingeteilte Übungsleiter eines Zeitplans.
- **Einteilen** dürfen alle, die den Termin leiten (``participants.can_lead``); sich selbst eintragen und vertreten
  geht bis zum Ende des Termins. „Übertragen“ und „Austragen“: eigene Zeile oder Leitung; „Vertreten“: fremde Zeile.
- **Übungsleiter fehlt:** Wird vor dem Termin der letzte abrechnungsrelevante Übungsleiter ausgetragen, bekommt der
  Termin ``trainer_missing_since`` und den Haken ``trainer_missing``; wer sich wieder einträgt, löscht die Markierung.
- **Stunden bestätigen** die Person selbst oder ihre Vertreter, nach Beginn und nur für abrechnungsrelevante
  Funktionen. Bestätigte Stunden lassen sich nicht übertragen oder austragen.
- **Sperre:** ``register_lock``/``locked_reason`` (``locks.py``) – gesperrte Teilnahmen lehnen Änderungen an Funktion,
  Zeit und Stunden ab.

Jede Änderung wird mit Bezug auf die betroffene Person protokolliert.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from typing import Any, cast

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.accounts.services import is_set_up, set_up_users
from portal.core import audit
from portal.core.models import Area
from portal.people import rights
from portal.people.models import Person

from . import hooks, organizers, registration, schedules, visibility
from .locks import locked_reason, locked_reasons, register_lock
from .models import (
    INACTIVE_STATUSES,
    Event,
    EventFunction,
    Occurrence,
    Participation,
    ParticipationStatus,
    Schedule,
    ScheduleTrainer,
)
from .participants import can_lead

__all__ = [
    "MAX_MINUTES",
    "TrainerError",
    "TrainerRow",
    "TrainerSection",
    "access_ids",
    "adjust_minutes",
    "assign_hints",
    "can_add_occurrence",
    "can_lead",
    "can_take_function",
    "cancel_after",
    "check_hours_right",
    "clear_function_checks",
    "confirm",
    "confirmable",
    "day_plan",
    "default_minutes",
    "eligible_for",
    "eligible_trainers",
    "function_unavailable",
    "functions_for",
    "hand_over",
    "has_access",
    "is_trainer",
    "leaves_without_billable",
    "locked_reason",
    "locked_reasons",
    "occurrence_day",
    "occurrence_locked",
    "open_confirmations",
    "register_assign_hint",
    "register_function_check",
    "register_lock",
    "remove_function",
    "remove_schedule_trainer",
    "restore_function_checks",
    "save_schedule_trainer",
    "schedule_trainers_by_day",
    "section",
    "sections",
    "set_function",
    "snapshot_function_checks",
    "substitute",
    "trainers_without_access",
    "unconfirm",
    "withdraw",
]

REGISTERED, CANCELLED = ParticipationStatus.REGISTERED, ParticipationStatus.CANCELLED
MAX_MINUTES = 24 * 60
CONFIRMED = "Die Stunden sind bestätigt. Nimm die Bestätigung zuerst zurück."
OVER = "Der Termin ist vorbei. Wende dich an die Leitung des Termins."


class TrainerError(Exception):
    """Die Änderung geht nicht; der Text ist für die Oberfläche."""


# Wer eine Funktion übernehmen darf


def _user_of(person: Person) -> Any:
    try:
        return person.user
    except ObjectDoesNotExist:
        return None


def has_access(person: Person) -> bool:
    """Aktiver, eingerichteter Benutzer (Passwort, Passkey oder schon regulär angemeldet, z. B. per Mail-Code)."""
    user = _user_of(person)
    return user is not None and user.is_active and is_set_up(user)


def _offered(function: EventFunction, event: Event) -> bool:
    """Für die Art der Veranstaltung angeboten: ohne Arten an der Funktion für alle, sonst nur für diese."""
    types = {item.pk for item in function.event_types.all()}
    return not types or event.event_type_id in types


def _function_unavailable(function: EventFunction, event: Event) -> str | None:
    """Warum die Funktion an der Veranstaltung nicht vergeben werden kann, sonst ``None``."""
    if function.department_id != event.department_id:
        return f"Die Funktion „{function}“ gehört zu einem anderen Veranstalter."
    if not function.is_active:
        return f"Die Funktion „{function}“ ist deaktiviert."
    if not _offered(function, event):
        return f"Die Funktion „{function}“ gibt es für diese Art von Veranstaltung nicht."
    return None


# Weitere Prüfungen, die andere Apps anmelden (Etappe 3: „Funktion nur mit Satz“); ``events`` kennt sie nicht.
# Eine Prüfung bekommt Person, Funktion, Veranstaltung und den Termintag und liefert den Grund oder ``None``. Optional
# prüft eine zweite Funktion viele Paare (Person, Funktion) an vielen Tagen auf einmal und liefert die Gründe je
# (Person-ID, Funktions-ID, Tag), nur für die, die nicht gehen (Zeitpläne, Abschnitt „Übungsleiter“).
FunctionCheck = Callable[[Person, EventFunction, Event, date], str | None]
Pair = tuple[Person, EventFunction]
BatchFunctionCheck = Callable[[list[Pair], Event, list[date]], dict[tuple[int, int, date], str]]
FunctionCheckRegistration = tuple[FunctionCheck, BatchFunctionCheck | None]
_function_checks: list[FunctionCheckRegistration] = []


def register_function_check(check: FunctionCheck, batch: BatchFunctionCheck | None = None) -> None:
    """Prüfung anmelden (in ``AppConfig.ready``), optional mit der Prüfung für viele Paare und Tage; doppeltes
    Anmelden zählt einmal."""
    if all(item != check for item, _ in _function_checks):
        _function_checks.append((check, batch))


def snapshot_function_checks() -> list[FunctionCheckRegistration]:
    """Stand der Anmeldungen, für Tests."""
    return list(_function_checks)


def clear_function_checks() -> None:
    _function_checks.clear()


def restore_function_checks(saved: list[FunctionCheckRegistration]) -> None:
    _function_checks.clear()
    _function_checks.extend(saved)


# Hinweise beim Einteilen, die andere Apps anmelden (Etappe 4a: fehlende Nachweise); ``events`` kennt sie nicht. Sie
# sperren nichts. Optional liefert eine zweite Funktion die Hinweise für viele Paare (Person, Veranstaltung) auf einmal
# je (Person-ID, Veranstaltungs-ID), z. B. für den ganzen Tagesplan.
AssignHint = Callable[[Person, Event], list[str]]
BatchAssignHint = Callable[[list[tuple[Person, Event]]], dict[tuple[int, int], list[str]]]
_assign_hints: list[tuple[AssignHint, BatchAssignHint | None]] = []


def register_assign_hint(func: AssignHint, batch: BatchAssignHint | None = None) -> None:
    """Hinweis anmelden (in ``AppConfig.ready``): ``func(person, event)`` liefert, was bei der Person fehlt (Namen);
    doppeltes Anmelden zählt einmal."""
    if all(item != func for item, _ in _assign_hints):
        _assign_hints.append((func, batch))


def assign_hints(pairs: list[tuple[Person, Event]]) -> dict[tuple[int, int], list[str]]:
    """Alle Namen je (Person-ID, Veranstaltungs-ID), nur für Paare mit Hinweisen."""
    found: dict[tuple[int, int], list[str]] = {}
    if not pairs:
        return found
    for func, batch in list(_assign_hints):
        hints = batch(pairs) if batch else {(person.pk, event.pk): func(person, event) for person, event in pairs}
        for key, names in hints.items():
            if names:
                found.setdefault(key, []).extend(names)
    return found


def _registered_reason(person: Person, function: EventFunction, event: Event, day: date) -> str | None:
    for check, _ in list(_function_checks):
        reason = check(person, function, event, day)
        if reason:
            return reason
    return None


def _registered_reasons(pairs: list[Pair], event: Event, days: list[date]) -> dict[tuple[int, int, date], str]:
    """``_registered_reason`` für viele Paare und Tage: Gründe je (Person-ID, Funktions-ID, Tag), nur für die, die
    nicht gehen. Prüfungen mit ``batch`` in fester Zahl Abfragen, die übrigen je Paar und Tag."""
    found: dict[tuple[int, int, date], str] = {}
    if not pairs or not days:
        return found
    for check, batch in list(_function_checks):
        if batch is not None:
            reasons = batch(pairs, event, days)
        else:
            reasons = {}
            for person, function in pairs:
                for day in days:
                    reason = check(person, function, event, day)
                    if reason:
                        reasons[(person.pk, function.pk, day)] = reason
        for key, reason in reasons.items():
            if reason:
                found.setdefault(key, reason)
    return found


def occurrence_day(occurrence: Occurrence) -> date:
    """Termintag: lokales Datum des Beginns."""
    return timezone.localdate(occurrence.starts_at)


def function_unavailable(person: Person, function: EventFunction, event: Event, day: date | None = None) -> str | None:
    """Warum die Person die Funktion an der Veranstaltung nicht übernehmen darf (für die Oberfläche), sonst ``None``.
    ``day`` ist der Termintag für die angemeldeten Prüfungen (``register_function_check``); leer = heute (Zeitpläne,
    neue Veranstaltungen)."""
    reason = _function_unavailable(function, event)
    if reason:
        return reason
    if not rights.is_trainer_for(person, event.department):
        return f"{person} ist kein Übungsleiter des Veranstalters."
    if not has_access(person):
        return f"{person} hat keinen eingerichteten, aktiven Zugang."
    return _registered_reason(person, function, event, day or timezone.localdate())


def can_take_function(person: Person, function: EventFunction, event: Event, day: date | None = None) -> bool:
    return function_unavailable(person, function, event, day) is None


def functions_for(event: Event) -> list[EventFunction]:
    """Aktive Funktionen des Veranstalters, die für die Art der Veranstaltung angeboten werden."""
    functions = EventFunction.objects.filter(department=event.department_id, is_active=True).prefetch_related(
        "event_types"
    )
    return [function for function in functions if _offered(function, event)]


def _trainer_persons(department: Any) -> QuerySet[Person]:
    """Übungsleiter des Veranstalters (Spec 6.3)."""
    roles = visibility.trainer_roles()
    if department is not None:
        roles = roles.filter(department=department)
    return Person.objects.filter(pk__in=roles.values("person_id")).order_by("last_name", "first_name", "pk")


def access_ids(person_ids: Any) -> set[int]:
    """IDs der Personen mit aktivem, eingerichtetem Benutzer (wie ``has_access``), in einer Abfrage."""
    users = User.objects.filter(person_id__in=person_ids, is_active=True)
    return set(set_up_users(users).values_list("person_id", flat=True))


Split = tuple[list[ScheduleTrainer], list[ScheduleTrainer]]


def schedule_trainers_by_day(schedule: Schedule, days: list[date]) -> dict[date, Split]:
    """Feste Einteilungen des Zeitplans je Termintag, aufgeteilt in die, für die ``function_unavailable`` nichts
    meldet, und die übrigen (Rolle oder Zugang weg, Funktion deaktiviert, angemeldete Prüfung schlägt am Termintag an
    …). Die eingebauten Prüfungen in fester Zahl Abfragen, die angemeldeten gebündelt (``_registered_reasons``)."""
    event = schedule.event
    entries = list(schedule.trainers.select_related("function", "person").prefetch_related("function__event_types"))
    if not entries:
        return {day: ([], []) for day in days}
    person_ids = [entry.person_id for entry in entries]
    roles = visibility.trainer_roles().filter(person_id__in=person_ids)
    if event.department_id is not None:
        roles = roles.filter(department_id=event.department_id)
    trainer_ids = set(roles.values_list("person_id", flat=True))
    allowed = access_ids(person_ids)
    usable = [
        entry
        for entry in entries
        if _function_unavailable(entry.function, event) is None
        and entry.person_id in trainer_ids
        and entry.person_id in allowed
    ]
    reasons = _registered_reasons([(entry.person, entry.function) for entry in usable], event, days)
    result: dict[date, Split] = {}
    for day in days:
        available = [entry for entry in usable if (entry.person_id, entry.function_id, day) not in reasons]
        result[day] = (available, [entry for entry in entries if entry not in available])
    return result


def available_schedule_trainers(schedule: Schedule, day: date | None = None) -> Split:
    """``schedule_trainers_by_day`` für einen Tag (leer = heute)."""
    day = day or timezone.localdate()
    return schedule_trainers_by_day(schedule, [day])[day]


def eligible_for(department: Any) -> list[Person]:
    """Übungsleiter des Veranstalters, die Funktionen übernehmen dürfen (Auswahl beim Einteilen)."""
    persons = _trainer_persons(department)
    allowed = access_ids(persons.values("pk"))
    return [person for person in persons if person.pk in allowed]


def eligible_trainers(event: Event) -> list[Person]:
    return eligible_for(event.department)


def trainers_without_access(department: Any) -> list[Person]:
    """Für die Seite „Funktionen“: Übungsleiter des Veranstalters ohne eingerichteten, aktiven Benutzer."""
    persons = _trainer_persons(department)
    allowed = access_ids(persons.values("pk"))
    return [person for person in persons if person.pk not in allowed]


# Hilfen


def _log(action: str, text: str, person_id: int, by: Any, changes: dict[str, Any] | None = None) -> None:
    audit.log(Area.EVENTS, action, text, actor=by, person_id=person_id, changes=changes)


def _check_lock(participation: Participation) -> None:
    reason = locked_reason(participation)
    if reason:
        raise TrainerError(reason)


def _reload(occurrence: Occurrence) -> Occurrence:
    return Occurrence.objects.select_related("event__department", "event__event_type").get(pk=occurrence.pk)


def _active_rows(occurrence: Occurrence) -> QuerySet[Participation]:
    return Participation.objects.filter(occurrence_id=occurrence.pk).exclude(status__in=INACTIVE_STATUSES)


def _has_billable(occurrence: Occurrence) -> bool:
    return _active_rows(occurrence).filter(function__is_billable=True).exists()


def _is_own(by: Any, person_id: int) -> bool:
    own = rights.person_of(by)
    return own is not None and own.pk == person_id


def occurrence_locked(occurrence: Occurrence) -> str | None:
    """Grund, wenn eine Funktion am Termin gesperrt ist (dann keine Änderung der Zeit), sonst ``None``. ``occurrence``
    darf schon die neue, noch nicht gespeicherte Zeit tragen: Geprüft wird die Zeile mit der gespeicherten Zeit und,
    als ungespeicherte Zeile, mit der neuen (ein Termin lässt sich nicht in einen gesperrten Monat verschieben)."""
    rows = (
        _active_rows(occurrence)
        .filter(function__isnull=False)
        .select_related("occurrence__event", "person", "function")
    )
    for row in rows:
        reason = locked_reason(row)
        if reason:
            return reason
        if row.occurrence.starts_at != occurrence.starts_at:
            moved = Participation(occurrence=occurrence, person=row.person, function=row.function, status=row.status)
            reason = locked_reason(moved)
            if reason:
                return reason
    return None


def _update_missing(occurrence: Occurrence, had_billable: bool, *, notify: bool = True) -> bool:
    """Nach einer Änderung an den Übungsleitern: ``trainer_missing_since`` setzen oder löschen. Liefert, ob der Haken
    ``trainer_missing`` folgen soll (vor dem Termin der letzte abrechnungsrelevante ausgetragen)."""
    occurrence.refresh_from_db(fields=["trainer_missing_since", "cancelled_at"])
    if _has_billable(occurrence):
        if occurrence.trainer_missing_since is not None:
            occurrence.trainer_missing_since = None
            occurrence.save(update_fields=["trainer_missing_since"])
        return False
    if had_billable and not occurrence.is_cancelled and occurrence.starts_at > timezone.now():
        occurrence.trainer_missing_since = timezone.now()
        occurrence.save(update_fields=["trainer_missing_since"])
        return notify
    return False


def _assign(occurrence: Occurrence, person: Person, function: EventFunction, by: Any) -> tuple[Participation, bool]:
    """Funktion setzen (in der Transaktion des Aufrufers): Eine Anmeldung als Teilnehmer wird umgestellt, eine
    abgemeldete Zeile wieder aktiv. Liefert die Teilnahme und ob ein Platz frei geworden ist."""
    existing = Participation.objects.filter(occurrence_id=occurrence.pk, person_id=person.pk).first()
    if existing is not None:
        _check_lock(existing)
    # Die Sperre prüft auch die künftige Zeile (noch ungespeichert, mit der neuen Funktion): Ein gesperrter Monat
    # nimmt keine neue abrechnungsrelevante Einteilung an.
    _check_lock(Participation(occurrence=occurrence, person=person, function=function, status=REGISTERED))
    if existing is not None and existing.is_active and existing.function_id is not None:
        raise TrainerError(f"{person} ist bereits als {existing.function} eingetragen.")
    reactivated = existing is None or not existing.is_active
    freed = (
        existing is not None
        and existing.status == REGISTERED
        and existing.function_id is None
        and not registration.counts_trainers(occurrence)
    )
    row = existing or Participation(occurrence=occurrence, person=person)
    row.function = function
    row.status = REGISTERED
    row.off_target = False
    if reactivated:
        row.registered_by = by if getattr(by, "pk", None) else None
        row.exception_by = None
        row.registered_at = timezone.now()
        row.confirmed_at = None
        row.confirmed_by = None
        row.minutes = None
    row.save()
    return row, freed


def _promote(occurrence: Occurrence, freed: bool, by: Any) -> None:
    if freed:
        registration.promote(occurrence, by=by)


# Einteilen und Austragen


def set_function(occurrence: Occurrence, person: Person, function: EventFunction, by: Any) -> Participation:
    """Person mit der Funktion eintragen: sich selbst (bis zum Ende des Termins) oder, wer den Termin leitet, jeden,
    der die Funktion übernehmen darf. Eine Anmeldung als Teilnehmer wird umgestellt; ein frei gewordener Platz wird
    von der Warteliste besetzt."""
    occurrence = _reload(occurrence)
    if not can_lead(by, occurrence):
        if not _is_own(by, person.pk):
            raise PermissionDenied
        if occurrence.ends_at <= timezone.now():
            raise TrainerError(OVER)
    if occurrence.is_cancelled:
        raise TrainerError("Der Termin ist abgesagt.")
    reason = function_unavailable(person, function, occurrence.event, occurrence_day(occurrence))
    if reason:
        raise TrainerError(reason)
    with transaction.atomic():
        had = _has_billable(occurrence)
        row, freed = _assign(occurrence, person, function, by)
        _log(
            "trainer_assign",
            f"{person} als {function} für Termin „{occurrence}“ eingetragen",
            person.pk,
            by,
            {"Funktion": [None, function.name]},
        )
        _update_missing(occurrence, had)
    _promote(occurrence, freed, by)
    if not _is_own(by, person.pk):
        hooks.emit("function_changed", participation=row, by=by, action="assigned")
    return row


def _active_function_row(participation: Participation) -> Participation:
    participation.refresh_from_db()
    if not participation.is_active or participation.function_id is None:
        raise TrainerError(f"{participation.person} ist nicht als Übungsleiter eingetragen.")
    return participation


def _withdraw(participation: Participation, by: Any) -> None:
    occurrence = _reload(participation.occurrence)
    # Sperre in der schreibenden Transaktion prüfen (SQLite ``IMMEDIATE``): Ein Einreichen kommt nicht dazwischen.
    with transaction.atomic():
        participation = _active_function_row(participation)
        _check_lock(participation)
        if participation.confirmed_at is not None:
            raise TrainerError(CONFIRMED)
        had = _has_billable(occurrence)
        participation.status = CANCELLED
        participation.save(update_fields=["status", "updated_at"])
        function = participation.function
        _log(
            "trainer_withdraw",
            f"{participation.person} als {function} von Termin „{occurrence}“ ausgetragen",
            participation.person_id,
            by,
            {"Funktion": [function.name if function else None, None]},
        )
        missing = _update_missing(occurrence, had)
    _promote(occurrence, registration.counts_trainers(occurrence), by)
    if not _is_own(by, participation.person_id):
        hooks.emit("function_changed", participation=participation, by=by, action="removed")
    if missing:
        hooks.emit("trainer_missing", occurrence=occurrence, by=by)


def withdraw(participation: Participation, by: Any) -> None:
    """„Austragen“: eigene Zeile oder wer den Termin leitet. Nicht bei bestätigten Stunden oder Sperre."""
    if not _is_own(by, participation.person_id) and not can_lead(by, participation.occurrence):
        raise PermissionDenied
    _withdraw(participation, by)


def remove_function(participation: Participation, by: Any) -> None:
    """Eine eingeteilte Person austragen; nur, wer den Termin leitet."""
    if not can_lead(by, participation.occurrence):
        raise PermissionDenied
    _withdraw(participation, by)


def leaves_without_billable(participation: Participation) -> bool:
    """Wäre der Termin ohne diese Teilnahme vor Beginn ohne abrechnungsrelevanten Übungsleiter? (Rückfrage)"""
    occurrence = participation.occurrence
    function = participation.function
    if not participation.is_active or function is None or not function.is_billable:
        return False
    if occurrence.is_cancelled or occurrence.starts_at <= timezone.now():
        return False
    others = _active_rows(occurrence).filter(function__is_billable=True).exclude(pk=participation.pk)
    return not others.exists()


# Übertragen und Vertreten


def _transfer(participation: Participation, to_person: Person, by: Any, *, action: str, verb: str) -> Participation:
    # Alles in der schreibenden Transaktion (SQLite ``IMMEDIATE``): Ein Einreichen kommt nicht zwischen Prüfen und
    # Schreiben.
    with transaction.atomic():
        participation = _active_function_row(participation)
        function = cast(EventFunction, participation.function)
        previous = participation.person
        if to_person.pk == previous.pk:
            raise TrainerError(f"{to_person} hat diese Funktion schon.")
        occurrence = _reload(participation.occurrence)
        if occurrence.is_cancelled:
            raise TrainerError("Der Termin ist abgesagt.")
        reason = function_unavailable(to_person, function, occurrence.event, occurrence_day(occurrence))
        if reason:
            raise TrainerError(reason)
        _check_lock(participation)
        if participation.confirmed_at is not None:
            raise TrainerError(CONFIRMED)
        had = _has_billable(occurrence)
        participation.status = CANCELLED
        participation.save(update_fields=["status", "updated_at"])
        row, _ = _assign(occurrence, to_person, function, by)
        text = f"Funktion {function} an Termin „{occurrence}“ von {previous} an {to_person} {verb}"
        changes = {"Person": [previous.display_name, to_person.display_name]}
        _log(action, text, previous.pk, by, changes)
        _log(action, text, to_person.pk, by, changes)
        _update_missing(occurrence, had)
    # Wird eine angemeldete Person Übungsleiter, kann ein Platz frei werden (auch wenn Übungsleiter zählen).
    registration.promote(occurrence, by=by)
    hooks.emit("handed_over", participation=row, previous_person=previous, by=by)
    return row


def hand_over(participation: Participation, to_person: Person, by: Any) -> Participation:
    """„Übertragen“: eigene Zeile oder wer den Termin leitet; an jemanden, der die Funktion übernehmen darf."""
    if not _is_own(by, participation.person_id) and not can_lead(by, participation.occurrence):
        raise PermissionDenied
    return _transfer(participation, to_person, by, action="trainer_hand_over", verb="übertragen")


def substitute(participation: Participation, person: Person, by: Any) -> Participation:
    """„Vertreten“: Die eigene Person übernimmt die Funktion einer anderen (bis zum Ende des Termins)."""
    if not _is_own(by, person.pk):
        raise PermissionDenied
    if participation.person_id == person.pk:
        raise TrainerError("Das ist deine eigene Einteilung.")
    if participation.occurrence.ends_at <= timezone.now():
        raise TrainerError(OVER)
    return _transfer(participation, person, by, action="trainer_substitute", verb="übernommen (Vertretung)")


# Termin


def can_add_occurrence(user: Any, event: Event, today: date | None = None) -> bool:
    """Einzelne Termine anlegen: Leitung und Administration des Veranstalters oder Übungsleiter des Veranstalters,
    die in einem laufenden Zeitplan der Veranstaltung fest eingeteilt sind."""
    if rights.can_manage_events(user, event.department):
        return True
    own = rights.person_of(user)
    if own is None or not rights.is_trainer_for(own, event.department):
        return False
    today = today or timezone.localdate()
    return (
        ScheduleTrainer.objects.filter(person=own, schedule__event=event, schedule__valid_from__lte=today)
        .filter(Q(schedule__valid_until__isnull=True) | Q(schedule__valid_until__gte=today))
        .exists()
    )


def cancel_after(occurrence: Occurrence, by: Any, reason: str = "") -> None:
    """„Hat nicht stattgefunden“: nach Beginn, durch die Leitung des Termins, ohne Nachricht. Nicht bei Sperre oder
    bestätigten Stunden."""
    occurrence = _reload(occurrence)
    if not can_lead(by, occurrence):
        raise PermissionDenied
    if not occurrence.has_started:
        raise TrainerError("Der Termin hat noch nicht begonnen.")
    if occurrence.is_cancelled:
        return
    locked = occurrence_locked(occurrence)
    if locked:
        raise TrainerError(locked)
    if Participation.objects.filter(occurrence_id=occurrence.pk, confirmed_at__isnull=False).exists():
        raise TrainerError("Für den Termin sind Stunden bestätigt. Nimm die Bestätigungen zuerst zurück.")
    with transaction.atomic():
        occurrence.cancelled_at = timezone.now()
        occurrence.cancel_reason = reason
        occurrence.save(update_fields=["cancelled_at", "cancel_reason"])
        changes = {"Grund": ["", reason]} if reason else {}
        audit.log(
            Area.EVENTS,
            "occurrence_not_held",
            f"Termin „{occurrence}“ hat nicht stattgefunden",
            actor=by,
            changes=changes,
        )


# Stunden


def default_minutes(occurrence: Occurrence) -> int:
    return int((occurrence.ends_at - occurrence.starts_at).total_seconds() // 60)


def check_hours_right(participation: Participation, by: Any) -> None:
    """Stunden bestätigen nur die Person selbst und ihre Vertreter (nicht die Leitung)."""
    if participation.person_id not in {person.pk for person in visibility.own_persons(by)}:
        raise PermissionDenied


def _check_minutes(minutes: int) -> None:
    if not isinstance(minutes, int) or not 0 < minutes <= MAX_MINUTES:
        raise TrainerError("Bitte gib die Minuten an (mehr als 0, höchstens 1440).")


def confirmable(participation: Participation) -> bool:
    """Abrechnungsrelevante Funktion, eingetragen, Termin begonnen und nicht abgesagt."""
    occurrence = participation.occurrence
    function = participation.function
    return (
        function is not None
        and function.is_billable
        and participation.status == REGISTERED
        and occurrence.has_started
        and not occurrence.is_cancelled
    )


def confirm(participation: Participation, minutes: int, by: Any) -> None:
    """Stunden bestätigen."""
    check_hours_right(participation, by)
    # Sperre in der schreibenden Transaktion prüfen (SQLite ``IMMEDIATE``).
    with transaction.atomic():
        participation.refresh_from_db()
        if not confirmable(participation):
            raise TrainerError("Stunden lassen sich nur nach Beginn für abrechnungsrelevante Funktionen bestätigen.")
        if participation.confirmed_at is not None:
            raise TrainerError("Die Stunden sind schon bestätigt.")
        _check_lock(participation)
        _check_minutes(minutes)
        participation.minutes = minutes
        participation.confirmed_at = timezone.now()
        participation.confirmed_by = by if getattr(by, "pk", None) else None
        participation.save(update_fields=["minutes", "confirmed_at", "confirmed_by", "updated_at"])
        _log(
            "hours_confirm",
            f"Stunden von {participation.person} für Termin „{participation.occurrence}“ bestätigt",
            participation.person_id,
            by,
            {"Minuten": [None, minutes]},
        )


def _confirmed_row(participation: Participation, by: Any) -> Participation:
    """Bestätigte, nicht gesperrte Zeile neu laden; in der schreibenden Transaktion des Aufrufers (SQLite
    ``IMMEDIATE``), damit kein Einreichen zwischen Prüfen und Schreiben kommt."""
    check_hours_right(participation, by)
    participation.refresh_from_db()
    if participation.confirmed_at is None:
        raise TrainerError("Die Stunden sind noch nicht bestätigt.")
    _check_lock(participation)
    return participation


def unconfirm(participation: Participation, by: Any) -> None:
    """Bestätigung zurücknehmen, solange nicht gesperrt."""
    with transaction.atomic():
        participation = _confirmed_row(participation, by)
        before = participation.minutes
        participation.minutes = None
        participation.confirmed_at = None
        participation.confirmed_by = None
        participation.save(update_fields=["minutes", "confirmed_at", "confirmed_by", "updated_at"])
        _log(
            "hours_unconfirm",
            f"Bestätigung der Stunden von {participation.person} für Termin „{participation.occurrence}“ "
            "zurückgenommen",
            participation.person_id,
            by,
            {"Minuten": [before, None]},
        )


def adjust_minutes(participation: Participation, minutes: int, by: Any) -> None:
    """Bestätigte Minuten ändern, solange nicht gesperrt."""
    with transaction.atomic():
        participation = _confirmed_row(participation, by)
        _check_minutes(minutes)
        if participation.minutes == minutes:
            return
        before = participation.minutes
        participation.minutes = minutes
        participation.save(update_fields=["minutes", "updated_at"])
        _log(
            "hours_adjust",
            f"Stunden von {participation.person} für Termin „{participation.occurrence}“ angepasst",
            participation.person_id,
            by,
            {"Minuten": [before, minutes]},
        )


def _own_rows(user: Any) -> QuerySet[Participation]:
    ids = [person.pk for person in visibility.own_persons(user)]
    return (
        Participation.objects.filter(person_id__in=ids, function__is_billable=True)
        .select_related("occurrence__event__department", "person", "function")
        .order_by("occurrence__starts_at", "person__last_name", "person__first_name", "pk")
    )


def open_confirmations(user: Any) -> list[Participation]:
    """Offene Bestätigungen der eigenen und vertretenen Personen: abrechnungsrelevant, begonnen, nicht abgesagt."""
    return list(
        _own_rows(user).filter(
            status=REGISTERED,
            confirmed_at__isnull=True,
            occurrence__starts_at__lte=timezone.now(),
            occurrence__cancelled_at__isnull=True,
        )
    )


# Tagesplan


def is_trainer(user: Any) -> bool:
    """Hat die eigene Person die Rolle Übungsleiter (im Verein oder einer aktiven Abteilung)?"""
    own = rights.person_of(user)
    return own is not None and bool(visibility.trainer_scopes([own]).get(own.pk))


def day_plan(user: Any, day: date) -> list[Occurrence]:
    """„Tagesplan“: Termine des Tages (Ortszeit) bei Veranstaltern, für die die eigene Person Übungsleiter ist."""
    own = rights.person_of(user)
    if own is None:
        return []
    scopes = visibility.trainer_scopes([own]).get(own.pk, set())
    if not scopes:
        return []
    departments = [item for item in scopes if item is not None]
    wanted = Q(event__department__isnull=True) | Q(event__department_id__in=departments)
    return list(
        Occurrence.objects.filter(
            wanted,
            starts_at__gte=schedules.local_datetime(day, time.min),
            starts_at__lt=schedules.local_datetime(day + timedelta(days=1), time.min),
        )
        .filter(Q(event__department__isnull=True) | Q(event__department__is_active=True))
        .select_related("event__department", "event__event_type")
        .order_by("starts_at", "pk")
    )


# Abschnitt „Übungsleiter“ am Termin


@dataclass
class TrainerRow:
    """Eine Funktion am Termin; ``no_access`` nur für die Leitung (Benutzer fehlt, ist deaktiviert oder nicht
    eingerichtet)."""

    participation: Participation
    no_access: bool = False
    can_hand_over: bool = False
    can_substitute: bool = False
    can_withdraw: bool = False
    locked: str = ""

    @property
    def person(self) -> Person:
        return self.participation.person

    @property
    def function(self) -> EventFunction | None:
        return self.participation.function

    @property
    def confirmed(self) -> bool:
        return self.participation.confirmed_at is not None


@dataclass
class TrainerSection:
    """Abschnitt „Übungsleiter“: sichtbar für Leitung, Übungsleiter des Veranstalters und Eingeteilte.
    ``own_functions``: „Mich als … eintragen“; ``candidates``/``functions``: Einteilen für die Leitung;
    ``no_functions``/``functions_url``: Hinweis für Leitung und Administration ohne Funktionen. ``hints``: was bei
    Eingeteilten und zur Auswahl Stehenden fehlt, nur für Leiter und Administratoren des Veranstalters."""

    occurrence: Occurrence
    visible: bool = False
    rows: list[TrainerRow] = field(default_factory=list)
    own: Person | None = None
    own_functions: list[EventFunction] = field(default_factory=list)
    candidates: list[Person] = field(default_factory=list)
    functions: list[EventFunction] = field(default_factory=list)
    leads: bool = False
    no_functions: bool = False
    functions_url: str = ""
    hints: list[tuple[Person, list[str]]] = field(default_factory=list)
    hint_persons: list[Person] = field(default_factory=list)


def section(user: Any, occurrence: Occurrence) -> TrainerSection:
    """Daten für ``events/_trainers.html``; ``occurrence.event`` vorab laden."""
    result = _section(user, occurrence)
    _add_hints([result])
    return result


def sections(user: Any, occurrences: list[Occurrence]) -> list[TrainerSection]:
    """``section`` für mehrere Termine (Tagesplan); die Hinweise werden für alle zusammen geholt."""
    result = [_section(user, occurrence) for occurrence in occurrences]
    _add_hints(result)
    return result


def _add_hints(found: list[TrainerSection]) -> None:
    pairs = {
        (person.pk, item.occurrence.event.pk): (person, item.occurrence.event)
        for item in found
        for person in item.hint_persons
    }
    hints = assign_hints(list(pairs.values()))
    for item in found:
        event_pk = item.occurrence.event.pk
        item.hints = [
            (person, hints[(person.pk, event_pk)]) for person in item.hint_persons if (person.pk, event_pk) in hints
        ]


def _section(user: Any, occurrence: Occurrence) -> TrainerSection:
    event = occurrence.event
    department = event.department
    own = rights.person_of(user)
    leads = can_lead(user, occurrence)
    is_trainer_here = own is not None and rights.is_trainer_for(own, department)
    rows = list(
        _active_rows(occurrence)
        .filter(function__isnull=False)
        .select_related("person", "function", "occurrence__event")
        .order_by("function__position", "function__name", "person__last_name", "person__first_name", "pk")
    )
    has_function = own is not None and any(row.person_id == own.pk for row in rows)
    result = TrainerSection(occurrence=occurrence, own=own, leads=leads)
    if not (leads or is_trainer_here or has_function):
        return result
    result.visible = True
    functions = functions_for(event)
    now = timezone.now()
    open_ = not occurrence.is_cancelled
    not_over = occurrence.ends_at > now
    allowed = access_ids([row.person_id for row in rows] + ([own.pk] if own is not None else []))
    own_access = own is not None and own.pk in allowed
    # Funktionen, die die eigene Person an diesem Termin übernehmen darf (angemeldete Prüfungen mit dem Termintag)
    offered: list[EventFunction] = []
    if own is not None and is_trainer_here and own_access:
        day = occurrence_day(occurrence)
        reasons = _registered_reasons([(own, function) for function in functions], event, [day])
        offered = [function for function in functions if (own.pk, function.pk, day) not in reasons]
    for row, reason in zip(rows, locked_reasons(rows), strict=True):
        own_row = own is not None and row.person_id == own.pk
        lock = reason or ""
        changeable = row.confirmed_at is None and not lock
        function = cast(EventFunction, row.function)
        may_take = (
            own is not None
            and not own_row
            and not has_function
            and open_
            and not_over
            and changeable
            and own_access
            and is_trainer_here
            and function.is_active
            and function in offered
        )
        result.rows.append(
            TrainerRow(
                participation=row,
                no_access=leads and row.person_id not in allowed,
                can_hand_over=open_ and changeable and (own_row or leads),
                can_substitute=may_take,
                can_withdraw=changeable and (own_row or leads),
                locked=lock,
            )
        )
    if own is not None and is_trainer_here and own_access and not has_function and open_ and not_over:
        result.own_functions = offered
    if leads and open_:
        assigned = {row.person_id for row in rows}
        result.candidates = [person for person in eligible_trainers(event) if person.pk not in assigned]
        result.functions = functions
    manages = rights.can_manage_events(user, department)
    if manages and open_:
        persons = {row.person.pk: row.person for row in result.rows}
        if result.functions:
            persons |= {person.pk: person for person in result.candidates}
        result.hint_persons = list(persons.values())
    if not functions and manages:
        result.no_functions = True
        if rights.can_configure_events(user, department):
            result.functions_url = reverse("event_functions", args=[organizers.scope_of(department)])
    return result


# Fest eingeteilte Übungsleiter eines Zeitplans


def _future(schedule: Schedule) -> QuerySet[Occurrence]:
    """Künftige Termine des Zeitplans; wegen Ferien abgesagte zählen mit, sie können wieder stattfinden."""
    active = Q(cancelled_at__isnull=True) | Q(closure_period__isnull=False)
    return schedule.occurrences.filter(active, starts_at__gt=timezone.now()).select_related("event")


def save_schedule_trainer(schedule: Schedule, person: Person, function: EventFunction, by: Any) -> ScheduleTrainer:
    """Person fest im Zeitplan einteilen oder ihre Funktion ändern; gilt für neue Termine und die künftigen, nicht
    gesperrten Termine des Zeitplans (bestätigte Stunden und andere Funktionen bleiben)."""
    event = schedule.event
    reason = function_unavailable(person, function, event)
    if reason:
        raise TrainerError(reason)
    freed: list[Occurrence] = []
    with transaction.atomic():
        entry = ScheduleTrainer.objects.filter(schedule=schedule, person=person).select_related("function").first()
        old = entry.function if entry else None
        if entry is not None and old == function:
            return entry
        entry = entry or ScheduleTrainer(schedule=schedule, person=person)
        entry.function = function
        entry.save()
        _log(
            "schedule_trainer_save",
            f"{person} im Zeitplan „{schedule}“ von Veranstaltung „{event}“ fest eingeteilt",
            person.pk,
            by,
            {"Funktion": [old.name if old else None, function.name]},
        )
        for occurrence in _future(schedule):
            row = Participation.objects.filter(occurrence=occurrence, person=person).first()
            if locked_reason(row or Participation(occurrence=occurrence, person=person)):
                continue
            had = _has_billable(occurrence)
            if old is not None:
                # Funktion geändert: nur aktive Zeilen mit der alten Funktion umstellen. Wer einen Termin abgegeben
                # oder sich ausgetragen hat, wird nicht wieder eingetragen.
                if row is None or not row.is_active or row.function_id != old.pk or row.confirmed_at is not None:
                    continue
                row.function = function
                row.save(update_fields=["function", "updated_at"])
            elif row is not None and row.is_active and row.function_id is not None:
                continue
            else:
                _, was_freed = _assign(occurrence, person, function, by)
                if was_freed:
                    freed.append(occurrence)
            _update_missing(occurrence, had, notify=False)
    for occurrence in freed:
        registration.promote(occurrence, by=by)
    return entry


def remove_schedule_trainer(entry: ScheduleTrainer, by: Any) -> None:
    """Feste Einteilung aufheben; die Person wird aus den künftigen, nicht gesperrten Terminen ausgetragen (ohne
    Nachricht: Die Leitung handelt selbst)."""
    schedule = entry.schedule
    freed: list[Occurrence] = []
    with transaction.atomic():
        rows = Participation.objects.filter(
            occurrence__in=_future(schedule), person_id=entry.person_id, function_id=entry.function_id
        ).exclude(status=CANCELLED)
        for row in rows.filter(confirmed_at__isnull=True).select_related("occurrence__event"):
            if locked_reason(row):
                continue
            occurrence = row.occurrence
            had = _has_billable(occurrence)
            row.status = CANCELLED
            row.save(update_fields=["status", "updated_at"])
            _update_missing(occurrence, had, notify=False)
            if registration.counts_trainers(occurrence):
                freed.append(occurrence)
        _log(
            "schedule_trainer_remove",
            f"Feste Einteilung von {entry.person} im Zeitplan „{schedule}“ von Veranstaltung „{schedule.event}“ "
            "aufgehoben",
            entry.person_id,
            by,
            {"Funktion": [entry.function.name, None]},
        )
        entry.delete()
    for occurrence in freed:
        registration.promote(occurrence, by=by)
