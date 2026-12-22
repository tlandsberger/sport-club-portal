"""Anmelden, Abmelden, Warteliste, Angaben bei der Anmeldung und Ausnahmen (Spec 6.5, 6.6).

- **Anmelden** dürfen Benutzer sich selbst und vertretene Personen, wenn der Termin für die Person selbst sichtbar ist
  (``visibility.person_q``, sonst 404: keine Teilnahme an fremden Abteilungen), der Anmeldezeitraum offen ist und
  die Person zur Zielgruppe passt; bei „Empfehlung“ auch außerhalb der Zielgruppe (``off_target``).
- **Höchstzahl:** Es zählen angemeldete Teilnehmer ohne Funktion, mit „Übungsleiter zählen zur Höchstzahl“ (Termin,
  sonst Veranstaltung) auch die mit Funktion. Ist sie erreicht, geht es auf die Warteliste. Nach dem Schreiben wird in
  derselben Transaktion erneut gezählt, damit die Höchstzahl auch bei gleichzeitigen Anmeldungen hält.
- **Abmelden** bis zum Anmeldeschluss (ohne Schluss: bis zum Beginn); danach und für andere nur, wer den Termin leitet
  (``force``). Wird ein Platz frei, rücken Personen von der Warteliste nach (Haken ``promoted``).
- **Ausnahmen** (außerhalb der Zielgruppe, nach Schluss, über die Höchstzahl) tragen Leitung und Übungsleiter des
  Termins ein, nur für aktive Mitglieder der veranstaltenden Abteilung bzw. aktive Vereinsmitglieder am Termintag;
  bei „Gäste willkommen“ auch für Gäste des Veranstalters (``guests.add_guest``).
- **Angaben:** ``answers = {"f<Feld-ID>": Wert, "q<Frage-ID>": Wert}``. Abteilungsfelder werden ins Abteilungsprofil
  übernommen, wenn sie selbst änderbar sind; Antworten auf eigene Fragen stehen nur an der Teilnahme.

Jede Änderung an einer Teilnahme wird mit Bezug auf die Person protokolliert.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import Http404
from django.utils import timezone

from portal.core import audit
from portal.core.models import Area
from portal.people import fields as people_fields
from portal.people import rights
from portal.people.models import (
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    FieldType,
    Person,
    RoleAssignment,
    RoleKind,
)

from . import hooks, targeting, visibility
from .locks import locked_reason
from .models import INACTIVE_STATUSES, Event, EventQuestion, Occurrence, Participation, ParticipationStatus, TargetMode
from .participants import can_lead

Window = Literal["not_yet", "open", "closed"]

REGISTERED, WAITLIST, CANCELLED, PENDING = (
    ParticipationStatus.REGISTERED,
    ParticipationStatus.WAITLIST,
    ParticipationStatus.CANCELLED,
    ParticipationStatus.PENDING,
)
CANDIDATES_MIN_CHARS = 3
CANDIDATES_LIMIT = 10
LEADER_ONLY = "Nur durch Übungs- oder Abteilungsleitung"
REQUIRED_MESSAGE = "Bitte fülle diese Pflichtangabe aus."
_PLAIN_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
_YES, _NO = "ja", "nein"


class RegistrationError(Exception):
    """Anmelden oder Abmelden geht nicht; der Text ist für die Oberfläche."""


# Zeitraum und Plätze


def window(occurrence: Occurrence, now: Any = None) -> Window:
    """Anmeldezeitraum: noch nicht offen, offen oder geschlossen (ohne Schluss ab Beginn)."""
    now = now or timezone.now()
    opens = occurrence.registration_opens_at
    if opens is not None and now < opens:
        return "not_yet"
    closes = occurrence.registration_closes_at or occurrence.starts_at
    if now >= closes or now >= occurrence.ends_at:
        return "closed"
    return "open"


def counts_trainers(occurrence: Occurrence) -> bool:
    """Zählen Übungsleiter (Teilnahmen mit Funktion) zur Höchstzahl? Der Termin geht vor der Veranstaltung."""
    if occurrence.trainers_count is not None:
        return occurrence.trainers_count
    return occurrence.event.trainers_count


def taken(occurrence: Occurrence) -> int:
    """Belegte Plätze: angemeldete Teilnehmer, mit ``counts_trainers`` auch die mit Funktion."""
    rows = Participation.objects.filter(occurrence_id=occurrence.pk, status=REGISTERED)
    if not counts_trainers(occurrence):
        rows = rows.filter(function__isnull=True)
    return rows.count()


def taken_many(occurrences: Iterable[Occurrence]) -> dict[int, int]:
    """Wie ``taken`` für viele Termine in einer Abfrage (``occurrence.event`` vorab laden)."""
    items = list(occurrences)
    plain: dict[int, int] = {}
    with_function: dict[int, int] = {}
    rows = Participation.objects.filter(occurrence_id__in=[item.pk for item in items], status=REGISTERED)
    for occurrence_id, function_id in rows.values_list("occurrence_id", "function_id"):
        target = plain if function_id is None else with_function
        target[occurrence_id] = target.get(occurrence_id, 0) + 1
    return {
        item.pk: plain.get(item.pk, 0) + (with_function.get(item.pk, 0) if counts_trainers(item) else 0)
        for item in items
    }


def waiting(occurrence: Occurrence) -> int:
    return Participation.objects.filter(occurrence_id=occurrence.pk, status=WAITLIST).count()


# Prüfen


def _is_own(by: Any, person: Person) -> bool:
    return person.pk in {item.pk for item in visibility.own_persons(by)}


def _sees(person: Person, occurrence: Occurrence) -> bool:
    return visibility.person_occurrences(person).filter(pk=occurrence.pk).exists()


def _match(occurrence: Occurrence, person: Person) -> targeting.Match:
    return targeting.match(occurrence, person, targeting.MatchContext.build([person], [occurrence]))


def _in_base_circle(occurrence: Occurrence, person: Person) -> bool:
    """Grundkreis; bei „Gäste willkommen“ zählen Gäste des Veranstalters dazu."""
    ctx = targeting.MatchContext.build([person], [occurrence])
    return targeting.in_base_circle(occurrence, person, ctx) or targeting.is_welcome_guest(occurrence, person, ctx)


def _active(occurrence: Occurrence, person: Person) -> Participation | None:
    return (
        Participation.objects.filter(occurrence_id=occurrence.pk, person_id=person.pk)
        .exclude(status__in=INACTIVE_STATUSES)
        .first()
    )


def check_register(occurrence: Occurrence, person: Person, by: Any, *, exception: bool = False) -> None:
    """Darf ``by`` die Person anmelden? Fremde Personen und Termine, die die Person nicht sieht: 404; Ausnahmen ohne
    Recht: 403; sonst ``RegistrationError`` mit dem Grund."""
    if exception:
        if not can_lead(by, occurrence):
            raise PermissionDenied
        if not _in_base_circle(occurrence, person):
            who = "Vereinsmitglieder" if occurrence.event.department_id is None else "Mitglieder der Abteilung"
            raise RegistrationError(f"Als Ausnahme lassen sich nur aktive {who} eintragen.")
    elif not _is_own(by, person) or not _sees(person, occurrence):
        raise Http404
    if occurrence.is_cancelled:
        raise RegistrationError("Der Termin ist abgesagt.")
    current = _active(occurrence, person)
    if current is not None:
        state = "steht bereits auf der Warteliste" if current.status == WAITLIST else "ist bereits angemeldet"
        raise RegistrationError(f"{person} {state}.")
    if exception:
        return
    state = window(occurrence)
    if state == "not_yet":
        raise RegistrationError("Die Anmeldung ist noch nicht geöffnet.")
    if state == "closed":
        raise RegistrationError("Die Anmeldung ist geschlossen.")
    if occurrence.event.target_mode == TargetMode.REQUIRED and _match(occurrence, person) == targeting.Match.NO:
        raise RegistrationError(f"{person} gehört nicht zur Zielgruppe. {LEADER_ONLY} möglich.")


def can_self_register(
    occurrence: Occurrence, match: targeting.Match, now: Any = None
) -> Literal["", "register", "leader_only"]:
    """Knopf für eine eigene Person ohne Teilnahme (``agenda``): „Anmelden“, „Nur durch Übungs- oder
    Abteilungsleitung“ oder nichts. ``occurrence.event`` vorab laden."""
    if occurrence.is_cancelled or window(occurrence, now) != "open":
        return ""
    if match == targeting.Match.NO and occurrence.event.target_mode == TargetMode.REQUIRED:
        return "leader_only"
    return "register"


def can_self_unregister(occurrence: Occurrence, now: Any = None) -> bool:
    return window(occurrence, now) != "closed"


# Anmelden, Abmelden, Nachrücken


def _log(action: str, text: str, participation: Participation, by: Any, changes: dict[str, Any] | None = None) -> None:
    audit.log(Area.EVENTS, action, text, actor=by, person_id=participation.person_id, changes=changes)


def register(
    occurrence: Occurrence,
    person: Person,
    by: Any,
    *,
    answers: dict[str, Any],
    exception: bool = False,
    note: str = "",
) -> Participation:
    """Person anmelden (bzw. als Ausnahme eintragen); ist die Höchstzahl erreicht, auf die Warteliste. Angaben werden
    geprüft (``ValidationError``); Pflichtangaben sind bei Ausnahmen optional."""
    with transaction.atomic():
        occurrence = Occurrence.objects.select_related("event__department").get(pk=occurrence.pk)
        event = occurrence.event
        check_register(occurrence, person, by, exception=exception)
        cleaned = clean_answers(event, answers, exception=exception)
        off_target = _match(occurrence, person) == targeting.Match.NO
        capacity = event.capacity
        # Voll oder schon jemand auf der Warteliste: hinten anstellen, niemand überholt die Warteliste.
        full = not exception and capacity is not None and (taken(occurrence) >= capacity or waiting(occurrence) > 0)
        existing = Participation.objects.filter(occurrence=occurrence, person=person).first()
        previous = existing.get_status_display() if existing else None
        participation = existing or Participation(occurrence=occurrence, person=person)
        participation.function = None
        participation.status = WAITLIST if full else REGISTERED
        participation.registered_by = by if getattr(by, "pk", None) else None
        participation.exception_by = participation.registered_by if exception else None
        participation.off_target = off_target
        participation.answers = cleaned
        participation.note = note.strip()
        participation.registered_at = timezone.now()
        participation.confirmed_at = None
        participation.confirmed_by = None
        participation.minutes = None
        participation.save()
        # Erneut zählen: Eine gleichzeitige Anmeldung kann den letzten Platz schon belegt haben.
        recount = participation.status == REGISTERED and not exception and capacity is not None
        if recount and capacity is not None and taken(occurrence) > capacity:
            participation.status = WAITLIST
            participation.save(update_fields=["status", "updated_at"])
        _write_profile(occurrence, person, cleaned, by, exception=exception)
        changes: dict[str, Any] = {"Status": [previous, participation.get_status_display()]}
        if off_target:
            changes["Außerhalb der Zielgruppe"] = [None, "ja"]
        if exception:
            _log(
                "participation_exception",
                f"{person} als Ausnahme für Termin „{occurrence}“ eingetragen",
                participation,
                by,
                changes,
            )
        else:
            where = " (Warteliste)" if participation.status == WAITLIST else ""
            text = f"{person} für Termin „{occurrence}“ angemeldet{where}"
            _log("participation_register", text, participation, by, changes)
    if off_target and not exception:
        hooks.emit("off_target", participation=participation, by=by)
    return participation


def unregister(participation: Participation, by: Any, *, force: bool = False) -> list[Participation]:
    """Abmelden: eigene Personen bis zum Anmeldeschluss; mit ``force`` jede Person zu jeder Zeit, wenn ``by`` den
    Termin leitet. Teilnahmen mit Funktion nicht (die ändert die Einteilung der Übungsleiter). Liefert die
    Nachgerückten; das Nachrücken läuft in derselben Transaktion."""
    occurrence = Occurrence.objects.select_related("event__department").get(pk=participation.occurrence_id)
    if participation.function_id is not None:
        raise RegistrationError("Funktionen der Übungsleiter änderst du über die Einteilung am Termin.")
    if force:
        if not can_lead(by, occurrence):
            raise PermissionDenied
    else:
        if not _is_own(by, participation.person):
            raise Http404
        if not can_self_unregister(occurrence):
            raise RegistrationError("Abmelden geht nur bis zum Anmeldeschluss. Wende dich an die Übungsleitung.")
    locked = locked_reason(participation)
    if locked:
        raise RegistrationError(locked)
    with transaction.atomic():
        participation.refresh_from_db()
        if participation.status in INACTIVE_STATUSES:
            return []
        freed = participation.status == REGISTERED
        before = participation.get_status_display()
        participation.status = CANCELLED
        participation.save(update_fields=["status", "updated_at"])
        person = participation.person
        if force:
            action, text = "participation_force_unregister", f"{person} von Termin „{occurrence}“ abgemeldet (Leitung)"
        else:
            action, text = "participation_unregister", f"{person} von Termin „{occurrence}“ abgemeldet"
        _log(action, text, participation, by, {"Status": [before, participation.get_status_display()]})
        promoted = _promote(occurrence, by) if freed else []
    _emit_promoted(promoted)
    return promoted


# Gäste ohne Benutzer (öffentlicher Anmeldelink, Gast-Seite)

GUEST_NOT_WELCOME = "Für diesen Termin ist keine Anmeldung als Gast möglich."
GUEST_USE_PORTAL = "Bitte melde dich im Portal an."


def check_guest_register(
    occurrence: Occurrence,
    person: Person,
    *,
    ctx: targeting.MatchContext | None = None,
    check_active: bool = True,
) -> None:
    """Darf sich ein Gast selbst anmelden (Anmeldelink, Gast-Seite)? Nur als Gast des Veranstalters bei „Gäste
    willkommen“, bei offenem Anmeldezeitraum, nicht abgesagt, und bei „Vorgabe“ nur passend zur Zielgruppe. Sonst
    ``RegistrationError`` mit dem Grund (in Du-Form). Für Listen: ``ctx`` vorab für alle Termine gebaut
    (``occurrence.event.department`` vorab geladen) und ``check_active=False``, wenn aktive Teilnahmen schon
    ausgeschlossen sind – dann ohne Abfragen je Termin."""
    department = occurrence.event.department
    if department is not None and not department.is_active:
        raise RegistrationError(GUEST_NOT_WELCOME)
    if ctx is None:
        ctx = targeting.MatchContext.build([person], [occurrence])
    if not targeting.is_welcome_guest(occurrence, person, ctx):
        raise RegistrationError(GUEST_NOT_WELCOME)
    when = timezone.localtime(occurrence.starts_at)
    label = f"{occurrence.event.title} am {when:%d.%m.%Y}"
    if occurrence.is_cancelled:
        raise RegistrationError(f"{label} ist abgesagt.")
    if check_active and _active(occurrence, person) is not None:
        raise RegistrationError(f"Für {label} bist du schon angemeldet.")
    state = window(occurrence)
    if state == "not_yet":
        raise RegistrationError(f"Die Anmeldung für {label} ist noch nicht geöffnet.")
    if state == "closed":
        raise RegistrationError(f"Die Anmeldung für {label} ist geschlossen.")
    if occurrence.event.target_mode == TargetMode.REQUIRED and targeting.match(occurrence, person, ctx) == (
        targeting.Match.NO
    ):
        raise RegistrationError(f"Für {label} gehörst du nicht zur Zielgruppe.")


def _place(occurrence: Occurrence, participation: Participation) -> None:
    """Angemeldet oder Warteliste nach Höchstzahl (wie ``register``), mit erneutem Zählen nach dem Schreiben."""
    capacity = occurrence.event.capacity
    full = capacity is not None and (taken(occurrence) >= capacity or waiting(occurrence) > 0)
    participation.status = WAITLIST if full else REGISTERED
    participation.registered_at = timezone.now()
    participation.save()
    if participation.status == REGISTERED and capacity is not None and taken(occurrence) > capacity:
        participation.status = WAITLIST
        participation.save(update_fields=["status", "updated_at"])


def register_guest(
    occurrence: Occurrence,
    person: Person,
    *,
    answers: dict[str, Any],
    note: str = "",
    pending: bool = False,
    cleaned: bool = False,
) -> Participation:
    """Gast meldet sich selbst an (ohne Benutzer, ``check_guest_register``). ``pending``: unbestätigt über den
    Anmeldelink, zählt nirgends mit (Ruling R1). ``cleaned``: ``answers`` sind schon in gespeicherter Form (z. B. aus
    dem Abteilungsprofil) und werden nicht ins Profil zurückgeschrieben. Protokolliert ohne Handelnden."""
    with transaction.atomic():
        occurrence = Occurrence.objects.select_related("event__department").get(pk=occurrence.pk)
        event = occurrence.event
        values = answers if cleaned else clean_answers(event, answers)
        # Abgefragte Felder zuerst ins Abteilungsprofil, damit die Zielgruppe sie sieht; bei einem Fehler rollt die
        # Transaktion alles zurück.
        if not cleaned:
            _write_profile(occurrence, person, values, None)
        check_guest_register(occurrence, person)
        existing = Participation.objects.filter(occurrence=occurrence, person=person).first()
        previous = existing.get_status_display() if existing else None
        participation = existing or Participation(occurrence=occurrence, person=person)
        participation.function = None
        participation.registered_by = None
        participation.exception_by = None
        participation.answers = values
        participation.note = note.strip()
        participation.confirmed_at = None
        participation.confirmed_by = None
        participation.minutes = None
        participation.off_target = _match(occurrence, person) == targeting.Match.NO
        if pending:
            participation.status = PENDING
            participation.registered_at = timezone.now()
            participation.save()
        else:
            _place(occurrence, participation)
        changes: dict[str, Any] = {"Status": [previous, participation.get_status_display()]}
        if participation.off_target:
            changes["Außerhalb der Zielgruppe"] = [None, "ja"]
        suffixes: dict[str, str] = {PENDING: " (unbestätigt)", WAITLIST: " (Warteliste)"}
        where = suffixes.get(participation.status, "")
        text = f"{person} als Gast für Termin „{occurrence}“ angemeldet{where}"
        _log("participation_guest_register", text, participation, None, changes)
    if participation.off_target and not pending:
        hooks.emit("off_target", participation=participation, by=None)
    return participation


def confirm_pending(participation: Participation) -> Participation:
    """Unbestätigte Teilnahme nach dem Bestätigen übernehmen: angemeldet oder Warteliste (Höchstzahl wie bei jeder
    Anmeldung). Ist der Termin inzwischen abgesagt, geschlossen oder passt der Gast nicht mehr, wird sie abgemeldet."""
    with transaction.atomic():
        participation = Participation.objects.select_for_update().get(pk=participation.pk)
        if participation.status != PENDING:
            return participation
        occurrence = Occurrence.objects.select_related("event__department").get(pk=participation.occurrence_id)
        person = participation.person
        problem = ""
        try:
            check_guest_register(occurrence, person)
        except RegistrationError as error:
            problem = str(error)
        if problem:
            participation.status = CANCELLED
            participation.save(update_fields=["status", "updated_at"])
            text = f"Unbestätigte Anmeldung von {person} für Termin „{occurrence}“ verfällt: {problem}"
            _log("participation_guest_expire", text, participation, None, {"Status": ["unbestätigt", "abgemeldet"]})
            return participation
        participation.off_target = _match(occurrence, person) == targeting.Match.NO
        _place(occurrence, participation)
        where = " (Warteliste)" if participation.status == WAITLIST else ""
        text = f"{person} hat die Anmeldung als Gast für Termin „{occurrence}“ bestätigt{where}"
        _log(
            "participation_guest_confirm",
            text,
            participation,
            None,
            {"Status": ["unbestätigt", participation.get_status_display()]},
        )
    if participation.off_target:
        hooks.emit("off_target", participation=participation, by=None)
    return participation


def unregister_guest(participation: Participation) -> list[Participation]:
    """Gast sagt über die Gast-Seite ab: bis zum Anmeldeschluss (unbestätigte jederzeit), nur bei einem Veranstalter,
    bei dem die Person (noch) Gast ist, und solange ihre Daten Gastdaten sind (Ruling R18; sonst im Portal). Liefert
    die Nachgerückten."""
    from .guests import editable_ids  # guests baut auf diesem Modul auf

    occurrence = Occurrence.objects.select_related("event__department").get(pk=participation.occurrence_id)
    if participation.function_id is not None:
        raise RegistrationError("Funktionen der Übungsleiter änderst du über die Einteilung am Termin.")
    roles = RoleAssignment.objects.filter(person_id=participation.person_id, kind=RoleKind.GUEST)
    organizer = occurrence.event.department_id
    is_guest_here = (
        roles.filter(department__isnull=True) if organizer is None else roles.filter(department_id=organizer)
    ).exists()
    if not is_guest_here or participation.person_id not in editable_ids([participation.person_id]):
        raise RegistrationError(GUEST_USE_PORTAL)
    if participation.status != PENDING and not can_self_unregister(occurrence):
        raise RegistrationError("Absagen geht nur bis zum Anmeldeschluss. Wende dich bitte an die Übungsleitung.")
    locked = locked_reason(participation)
    if locked:
        raise RegistrationError(locked)
    with transaction.atomic():
        participation.refresh_from_db()
        if participation.status == CANCELLED:
            return []
        freed = participation.status == REGISTERED
        before = participation.get_status_display()
        participation.status = CANCELLED
        participation.save(update_fields=["status", "updated_at"])
        text = f"{participation.person} hat als Gast für Termin „{occurrence}“ abgesagt (Gast-Seite)"
        _log("participation_guest_unregister", text, participation, None, {"Status": [before, "abgemeldet"]})
        promoted = _promote(occurrence, None) if freed else []
    _emit_promoted(promoted)
    return promoted


PARTICIPATION_IN_USE = (
    "Die Teilnahme gehört zu einer eingereichten oder freigegebenen Abrechnung und lässt sich nicht löschen. "
    "Dazu muss die Abrechnung zuerst zurückgegeben werden."
)
OCCURRENCE_IN_USE = (
    "Der Termin hat Teilnahmen aus einer eingereichten oder freigegebenen Abrechnung und lässt sich nicht löschen. "
    "Dazu muss die Abrechnung zuerst zurückgegeben werden."
)


def delete_participation(participation: Participation, by: Any) -> list[Participation]:
    """Teilnahme löschen (technische Verwaltung), protokollieren und freie Plätze von der Warteliste besetzen. Steckt
    sie in einer eingereichten oder freigegebenen Abrechnung (geschützter Verweis), ``ValidationError``."""
    with transaction.atomic():
        occurrence = Occurrence.objects.select_related("event").get(pk=participation.occurrence_id)
        freed = participation.status == REGISTERED
        text = f"Teilnahme von {participation.person} an Termin „{occurrence}“ gelöscht"
        person_id = participation.person_id
        try:
            with transaction.atomic():
                participation.delete()
        except ProtectedError:
            raise ValidationError(PARTICIPATION_IN_USE) from None
        audit.log(Area.EVENTS, "participation_delete", text, actor=by, person_id=person_id)
        promoted = _promote(occurrence, by) if freed else []
    _emit_promoted(promoted)
    return promoted


def _promote(occurrence: Occurrence, by: Any) -> list[Participation]:
    """Nachrücken ohne Haken; läuft in der Transaktion des Aufrufers."""
    promoted: list[Participation] = []
    with transaction.atomic():
        occurrence = Occurrence.objects.select_related("event").get(pk=occurrence.pk)
        if occurrence.is_cancelled or occurrence.starts_at <= timezone.now():
            return []
        queue = Participation.objects.filter(occurrence=occurrence, status=WAITLIST).select_related("person")
        capacity = occurrence.event.capacity
        if capacity is not None:
            free = capacity - taken(occurrence)
            if free <= 0:
                return []
            queue = queue[:free]
        for participation in queue:
            participation.status = REGISTERED
            participation.save(update_fields=["status", "updated_at"])
            text = f"{participation.person} ist für Termin „{occurrence}“ von der Warteliste nachgerückt"
            _log("participation_promote", text, participation, by, {"Status": ["Warteliste", "angemeldet"]})
            promoted.append(participation)
    return promoted


def _emit_promoted(promoted: list[Participation]) -> None:
    for participation in promoted:
        hooks.emit("promoted", participation=participation)


def promote(occurrence: Occurrence, by: Any = None) -> list[Participation]:
    """Freie Plätze von der Warteliste besetzen, in Reihenfolge der Anmeldung; nur vor Beginn und nicht bei
    abgesagten Terminen. Haken ``promoted`` je Nachgerücktem."""
    promoted = _promote(occurrence, by)
    _emit_promoted(promoted)
    return promoted


def promote_upcoming(event: Event, by: Any = None) -> None:
    """Nach einer Änderung der Höchstzahl: auf allen kommenden Terminen mit Warteliste nachrücken."""
    occurrences = Occurrence.objects.filter(
        event=event, cancelled_at__isnull=True, starts_at__gt=timezone.now(), participations__status=WAITLIST
    ).distinct()
    for occurrence in occurrences:
        promote(occurrence, by=by)


# Angaben bei der Anmeldung


def registration_fields(event: Event) -> list[FieldDefinition]:
    """Abgefragte, aktive Felder der veranstaltenden Abteilung (Vereinsveranstaltungen haben keine)."""
    if event.department_id is None:
        return []
    return list(
        event.registration_fields.filter(department_id=event.department_id, is_active=True).prefetch_related("options")
    )


def has_questions(event: Event) -> bool:
    """Fragt die Anmeldung etwas ab (Abteilungsfelder oder eigene Fragen)? Wie ``AnswersForm.has_questions``, ohne
    Formular und unabhängig von der Person."""
    return bool(registration_fields(event)) or event.questions.exists()


def _is_empty(raw: Any) -> bool:
    return raw is None or raw == [] or (isinstance(raw, str) and not raw.strip())


def _clean_question(question: EventQuestion, raw: Any) -> Any:
    kind = question.type
    invalid = ValidationError(f"{question.label}: ungültige Angabe.")
    if kind == FieldType.TEXT:
        return str(raw).strip()
    if kind == FieldType.NUMBER:
        text = str(raw).strip().replace(",", ".")
        if not isinstance(raw, Decimal) and not _PLAIN_NUMBER.fullmatch(text):
            raise ValidationError(f"{question.label}: Bitte eine Zahl eingeben.")
        try:
            number = raw if isinstance(raw, Decimal) else Decimal(text)
        except InvalidOperation:
            raise invalid from None
        if not number.is_finite():
            raise invalid
        return format(number, "f")
    if kind == FieldType.CHOICE:
        if str(raw) not in question.options:
            raise invalid
        return str(raw)
    if kind == FieldType.MULTI_CHOICE:
        items = [str(item) for item in (raw if isinstance(raw, list | tuple | set) else [raw])]
        if any(item not in question.options for item in items):
            raise invalid
        return list(dict.fromkeys(items))
    if kind == FieldType.BOOLEAN:
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in {_YES, "true", "1", "on"}:
            return True
        if text in {_NO, "false", "0", "off"}:
            return False
        raise invalid
    raise invalid


def clean_answers(event: Event, answers: dict[str, Any], *, exception: bool = False) -> dict[str, Any]:
    """Angaben prüfen und in die gespeicherte Form bringen; unbekannte Schlüssel fallen weg. Pflichtangaben fehlen
    nur bei Ausnahmen ungestraft. Fehler als ``ValidationError``."""
    result: dict[str, Any] = {}
    errors: list[str] = []
    for definition in registration_fields(event):
        key, raw = f"f{definition.pk}", answers.get(f"f{definition.pk}")
        if _is_empty(raw):
            if definition.required and not exception:
                errors.append(f"{definition.label}: {REQUIRED_MESSAGE}")
            continue
        try:
            result[key] = people_fields.clean_value(definition, raw)
        except ValidationError as error:
            errors.extend(error.messages)
    for question in event.questions.all():
        key, raw = f"q{question.pk}", answers.get(f"q{question.pk}")
        if _is_empty(raw):
            if question.required and not exception:
                errors.append(f"{question.label}: {REQUIRED_MESSAGE}")
            continue
        try:
            result[key] = _clean_question(question, raw)
        except ValidationError as error:
            errors.extend(error.messages)
    if errors:
        raise ValidationError(errors)
    return result


def _profile_editor(occurrence: Occurrence, person: Person, by: Any, *, exception: bool) -> bool | None:
    """Wie dürfen Angaben ins Abteilungsprofil? ``True``: als Selbstpflege (eigene oder vertretene Anmeldung),
    ``False``: als Pflege durch die Leitung (Ausnahme mit ``rights.can_edit_field_values``), ``None``: gar nicht.
    Immer nur für aktive Mitglieder der veranstaltenden Abteilung am Termintag."""
    department = occurrence.event.department
    if department is None:
        return None
    if exception:
        return False if rights.can_edit_field_values(by, department, person) else None
    return True


def _write_profile(
    occurrence: Occurrence, person: Person, cleaned: dict[str, Any], by: Any, *, exception: bool = False
) -> None:
    """Selbst änderbare Abteilungsfelder ins Abteilungsprofil übernehmen: bei eigener oder vertretener Anmeldung; bei
    Ausnahmen nur, wenn ``by`` die Felder der Person pflegen darf. Nur bei aktiver Mitgliedschaft am Termintag. Bei
    Gästen des Veranstalters, die nicht Mitglied sind, alle abgefragten Felder (sie haben kein „Meine Daten“)."""
    event = occurrence.event
    department_id = event.department_id
    asked = [item for item in registration_fields(event) if cleaned.get(f"f{item.pk}") is not None]
    if department_id is None or not asked:
        return
    day = targeting.occurrence_day(occurrence)
    member = (
        DepartmentMembership.objects.filter(person=person, department_id=department_id, joined_on__lte=day)
        .filter(Q(left_on__isnull=True) | Q(left_on__gte=day))
        .exists()
    )
    guest = not member and _is_organizer_guest(occurrence, person) and _guest_data(person)
    mode = False if guest else _profile_editor(occurrence, person, by, exception=exception)
    values = {item.key: cleaned[f"f{item.pk}"] for item in asked if guest or item.self_editable}
    if not values or mode is None or not (member or guest):
        return
    profile, _created = DepartmentProfile.objects.get_or_create(person=person, department_id=department_id)
    actor = by if getattr(by, "pk", None) else None
    how = f"Anmeldung zu „{occurrence}“" if mode else f"Ausnahme für „{occurrence}“"
    if guest:
        how = f"Gast bei „{occurrence}“"
    people_fields.set_values(profile, values, actor, self_service=mode, how=how)


def _guest_data(person: Person) -> bool:
    """Werden die Daten der Person als Gastdaten gepflegt (``guests.editable_ids``)? Sonst gelten die normalen
    Regeln (``rights.can_edit_field_values``)."""
    from . import guests

    return person.pk in guests.editable_ids([person.pk])


def _is_organizer_guest(occurrence: Occurrence, person: Person) -> bool:
    ctx = targeting.MatchContext.build([person], [occurrence])
    return targeting.is_welcome_guest(occurrence, person, ctx)


def _question_field(question: EventQuestion, required: bool) -> forms.Field:
    common: dict[str, Any] = {
        "label": question.label,
        "required": required,
        "error_messages": {"required": REQUIRED_MESSAGE},
    }
    kind = question.type
    if kind == FieldType.NUMBER:
        return people_fields.GermanDecimalField(widget=forms.TextInput(attrs={"inputmode": "decimal"}), **common)
    if kind == FieldType.CHOICE:
        return forms.ChoiceField(choices=[("", "---------"), *((item, item) for item in question.options)], **common)
    if kind == FieldType.MULTI_CHOICE:
        return forms.MultipleChoiceField(
            choices=[(item, item) for item in question.options], widget=forms.CheckboxSelectMultiple, **common
        )
    if kind == FieldType.BOOLEAN:
        return forms.TypedChoiceField(
            choices=[(_YES, "Ja"), (_NO, "Nein")],
            widget=forms.RadioSelect,
            coerce=lambda value: value == _YES,
            empty_value=None,
            **common,
        )
    return forms.CharField(max_length=500, **common)


def _initial_question(question: EventQuestion, value: Any) -> Any:
    """Letzte Antwort als Startwert, nur wenn sie noch zur Frage passt."""
    try:
        cleaned = _clean_question(question, value)
    except ValidationError:
        return None
    if question.type == FieldType.BOOLEAN:
        return _YES if cleaned else _NO
    if question.type == FieldType.NUMBER:
        return str(cleaned).replace(".", ",")
    return cleaned


def _initial_field(definition: FieldDefinition, value: Any) -> Any:
    """Gespeicherter Wert (Profil oder letzte Antwort) als Startwert; gelöschte Auswahlwerte fallen weg."""
    options = {option.pk for option in definition.options.all()}
    if definition.type == FieldType.CHOICE:
        return str(value) if value in options else None
    if definition.type == FieldType.MULTI_CHOICE:
        return [str(pk) for pk in (value if isinstance(value, list) else []) if pk in options] or None
    if definition.type == FieldType.NUMBER:
        return str(value).replace(".", ",")
    return value


def initial_field_value(definition: FieldDefinition, value: Any) -> Any:
    """Gespeicherter Wert eines Abteilungsfelds als Startwert eines Formularfelds (``people_fields.form_field``)."""
    return _initial_field(definition, value)


class AnswersForm(forms.Form):
    """Angaben bei der Anmeldung: Felder ``f<ID>`` und ``q<ID>`` und ein freier Hinweis."""

    note = forms.CharField(
        label="Hinweis",
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Für die Übungsleiter, z. B. „komme später“.",
    )

    def __init__(self, *args: Any, extra: dict[str, forms.Field], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        note = self.fields.pop("note")
        self.fields.update(extra)
        self.fields["note"] = note

    @property
    def has_questions(self) -> bool:
        return len(self.fields) > 1

    def answers(self) -> dict[str, Any]:
        return {key: value for key, value in self.cleaned_data.items() if key != "note"}


def answers_form(
    event: Event, person: Person | None, *, exception: bool = False, data: Any = None, by: Any = None
) -> AnswersForm:
    """Formular der Angaben, vorbelegt aus dem Abteilungsprofil bzw. der letzten Antwort der Person bei dieser
    Veranstaltung. Bei Ausnahmen sind alle Angaben optional; Abteilungsfelder sind dann nur vorbelegt, wenn ``by``
    die Felder der Person pflegen darf (``rights.can_edit_field_values``). Ohne Person (neuer Gast) leer."""
    definitions = registration_fields(event)
    questions = list(event.questions.all())
    extra: dict[str, forms.Field] = {}
    for definition in definitions:
        field = people_fields.form_field(definition, definition.required and not exception)
        field.error_messages["required"] = REQUIRED_MESSAGE
        extra[f"f{definition.pk}"] = field
    for question in questions:
        extra[f"q{question.pk}"] = _question_field(question, question.required and not exception)
    initial: dict[str, Any] = {}
    if extra and person is not None:
        last = (
            Participation.objects.filter(person=person, occurrence__event=event)
            .exclude(answers={})
            .order_by("-registered_at", "-pk")
            .first()
        )
        previous = last.answers if last else {}
        prefill_fields = not exception or (
            event.department is not None and rights.can_edit_field_values(by, event.department, person)
        )
        profile = (
            DepartmentProfile.objects.filter(person=person, department_id=event.department_id or 0).first()
            if definitions and prefill_fields
            else None
        )
        stored = profile.values if profile else {}
        for definition in definitions if prefill_fields else []:
            value = stored.get(definition.key, previous.get(f"f{definition.pk}"))
            found = _initial_field(definition, value) if value is not None else None
            if found is not None:
                initial[f"f{definition.pk}"] = found
        for question in questions:
            value = previous.get(f"q{question.pk}")
            found = _initial_question(question, value) if value is not None else None
            if found is not None:
                initial[f"q{question.pk}"] = found
    return AnswersForm(data, extra=extra, initial=initial)


def answer_sources(
    participations: Iterable[Participation],
) -> tuple[dict[int, FieldDefinition], dict[int, EventQuestion]]:
    """Felder und Fragen zu den Angaben vieler Teilnahmen in höchstens drei Abfragen."""
    field_ids: set[int] = set()
    question_ids: set[int] = set()
    for participation in participations:
        for key in participation.answers or {}:
            if key.startswith("f") and key[1:].isdigit():
                field_ids.add(int(key[1:]))
            elif key.startswith("q") and key[1:].isdigit():
                question_ids.add(int(key[1:]))
    definitions = (
        {item.pk: item for item in FieldDefinition.objects.filter(pk__in=field_ids).prefetch_related("options")}
        if field_ids
        else {}
    )
    questions = {item.pk: item for item in EventQuestion.objects.filter(pk__in=question_ids)} if question_ids else {}
    return definitions, questions


def _question_text(value: Any) -> str:
    if isinstance(value, bool):
        return "Ja" if value else "Nein"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def answer_texts(
    participation: Participation,
    sources: tuple[dict[int, FieldDefinition], dict[int, EventQuestion]] | None = None,
) -> list[tuple[str, str]]:
    """Bezeichnung und Anzeigewert der Angaben: zuerst Abteilungsfelder, dann eigene Fragen, je in ihrer Reihenfolge.
    Angaben zu gelöschten Feldern und Fragen fallen weg."""
    definitions, questions = sources if sources is not None else answer_sources([participation])
    answers = participation.answers or {}
    result: list[tuple[str, str]] = []
    for definition in sorted(definitions.values(), key=lambda item: (item.position, item.pk)):
        key = f"f{definition.pk}"
        if key in answers and answers[key] is not None:
            result.append((definition.label, people_fields.display_value(definition, answers[key])))
    event_id = participation.occurrence.event_id
    for question in sorted(questions.values(), key=lambda item: (item.position, item.pk)):
        key = f"q{question.pk}"
        if question.event_id == event_id and key in answers and answers[key] is not None:
            text = _question_text(answers[key])
            if question.type == FieldType.NUMBER:
                text = text.replace(".", ",")
            result.append((question.label, text))
    return result


# Ausnahmen


def exception_candidates(occurrence: Occurrence, query: str, by: Any) -> list[Person]:
    """Für „Ausnahme eintragen“: aktive Mitglieder der veranstaltenden Abteilung (Verein: aktive Vereinsmitglieder)
    am Termintag, ohne bereits Eingetragene; ab drei Zeichen, höchstens zehn, nach Namen."""
    if not can_lead(by, occurrence):
        raise PermissionDenied
    query = query.strip()
    if len(query) < CANDIDATES_MIN_CHARS:
        return []
    present = Participation.objects.filter(occurrence_id=occurrence.pk).exclude(status__in=INACTIVE_STATUSES)
    persons = targeting.base_circle(occurrence).exclude(pk__in=present.values("person_id"))
    for word in query.split():
        persons = persons.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
    return list(persons.order_by("last_name", "first_name", "pk")[:CANDIDATES_LIMIT])
