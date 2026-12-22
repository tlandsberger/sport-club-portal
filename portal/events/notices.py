"""Benachrichtigungen rund um Termine (Spec 6.7–6.10): Push-Benachrichtigung, sonst Mail.

Sofort (über die Haken in ``hooks.py``): Absage, „findet doch statt“, Änderung, Nachrücken, Übergabe und Vertretung,
Einteilung durch andere, außerhalb der Zielgruppe, Übungsleiter fehlt, Ferien und Feiertage (gebündelt). Über den
Zeitplaner (alle 5 Minuten): Anmeldung offen und Erinnerung vor dem Anmeldeschluss (nur Einzeltermine), Stunden
bestätigen, Übungsleiter fehlt zwei Tage vorher.

Gäste ohne Benutzer bekommen Absage, „findet doch statt“, Änderung, Nachrücken und Ferien je Termin per Mail mit der
aktuellen Kalenderdatei (``guest_mail.notice``); unbestätigte Anmeldungen zählen nirgends mit (Ruling R1).

Schlüssel je Anlass und Termin, bei Nachrichten über eine bestimmte Person auch mit der Person, damit nichts doppelt
rausgeht. Jede Nachricht trägt das Branding des Veranstalters. Die Knöpfe an Push-Benachrichtigungen prüfen die
Rechte erneut über die Services.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q, QuerySet
from django.http import Http404
from django.urls import reverse
from django.utils import formats, timezone

from portal.accounts.models import User
from portal.club import branding
from portal.club.models import Department
from portal.core import scheduler
from portal.notifications import services as notifications
from portal.notifications.models import SentNotification
from portal.notifications.services import Action, ActionResult
from portal.people.models import Person, RoleKind
from portal.people.services import recipients

from . import guest_mail, hooks, registration, targeting, trainers, visibility
from .locks import locked_reason
from .models import INACTIVE_STATUSES, Event, EventFavorite, Occurrence, Participation, ParticipationStatus, TargetMode

REGISTERED = ParticipationStatus.REGISTERED

# „Anmeldung offen“ höchstens so lange vor dem Termin: Das Versandprotokoll wird nach ``KEEP_DAYS`` geleert, frühere
# Nachrichten gingen sonst ein zweites Mal raus.
OPEN_AHEAD = timedelta(days=notifications.KEEP_DAYS - 1)
# Ohne „Anmeldung öffnet“ erst so lange nach dem Anlegen des Termins: Zielgruppen und Angaben folgen oft danach.
ANNOUNCE_DELAY = timedelta(minutes=60)
DEADLINE_AHEAD = timedelta(hours=24)
# Nach „Anmeldung offen“ folgt so lange keine Erinnerung.
DEADLINE_QUIET = timedelta(hours=12)
CONFIRM_LOOKBACK = timedelta(days=3)
TRAINER_MISSING_AHEAD = timedelta(days=2)
LISTED = 10

ACTION_REGISTER = "event_register"
ACTION_UNREGISTER = "event_unregister"
ACTION_CONFIRM = "event_confirm_hours"
FAILED = "Das hat nicht geklappt. Öffne bitte das Portal."


# Texte


def _when(occurrence: Occurrence) -> str:
    local = timezone.localtime(occurrence.starts_at)
    return f"{formats.date_format(local, 'D, d.m.')} um {local:%H:%M} Uhr"


def _day(occurrence: Occurrence) -> str:
    """Tag für den Betreff, damit man die Absage ohne Öffnen zuordnen kann."""
    return formats.date_format(timezone.localtime(occurrence.starts_at), "D, d.m.")


def _at(occurrence: Occurrence) -> str:
    return f"{occurrence.event.title} am {_when(occurrence)}"


def _url(occurrence: Occurrence) -> str:
    return reverse("occurrence_detail", args=[occurrence.pk])


def _stamp(moment: datetime | None = None) -> int:
    return int((moment or timezone.now()).timestamp() * 1000)


def _is_self(person: Person) -> bool:
    """Geht die Nachricht an die Person selbst (dann „du“) oder an ihre Vertreter?"""
    return any(user.person_id == person.pk for user in recipients(person))


def _send(
    person: Person,
    key: str,
    title: str,
    body: str,
    url: str,
    *,
    kind: str,
    department: Department | None,
    actions: Iterable[Action] = (),
    exclude: Any = None,
) -> None:
    notifications.notify_person(
        person, key, title, body, url, department=department, kind=kind, actions=actions, exclude=exclude
    )


def _involved(occurrence: Occurrence) -> list[Person]:
    """Angemeldete, Warteliste und eingeteilte Übungsleiter."""
    rows = (
        Participation.objects.filter(occurrence_id=occurrence.pk)
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("person")
        .order_by("person_id")
    )
    return [row.person for row in rows]


def _leaders(department: Department | None) -> QuerySet[Person]:
    """Leitung des Veranstalters: Abteilungsleiter, ohne solche und für den Verein die Vereinsleiter (keine
    Administratoren)."""
    if department is not None:
        heads = Person.objects.filter(
            role_assignments__kind=RoleKind.DEPARTMENT_HEAD, role_assignments__department=department
        )
        if heads.exists():
            return heads.distinct().order_by("pk")
    club = Person.objects.filter(role_assignments__kind=RoleKind.CLUB_HEAD, role_assignments__department__isnull=True)
    return club.distinct().order_by("pk")


def _active_organizer(prefix: str = "") -> Q:
    return Q(**{f"{prefix}event__department__isnull": True}) | Q(**{f"{prefix}event__department__is_active": True})


# Sofort: Absage und Änderung


def _to_involved(occurrence: Occurrence, key: str, title: str, body: str, *, kind: str, by: Any) -> None:
    """Eine Nachricht je Benutzer an alle Beteiligten (auch für mehrere vertretene Personen nur einmal)."""
    department = occurrence.event.department
    persons = _involved(occurrence)
    guest_ids = guest_mail.guest_ids(persons)
    for person in persons:
        _send(person, key, title, body, _url(occurrence), kind=kind, department=department, exclude=by)
        if person.pk in guest_ids:
            guest_mail.notice(person, [occurrence], title, body)


def cancelled(occurrence: Occurrence, by: Any = None) -> None:
    if occurrence.ends_at <= timezone.now():
        return
    body = f"{_at(occurrence)} fällt aus."
    if occurrence.cancel_reason:
        body += f" Grund: {occurrence.cancel_reason}"
    title = f"Abgesagt: {occurrence.event.title} am {_day(occurrence)}"
    key = f"cancelled:{occurrence.pk}:{_stamp(occurrence.cancelled_at)}"
    _to_involved(occurrence, key, title, body, kind="cancelled", by=by)


def uncancelled(occurrence: Occurrence, by: Any = None) -> None:
    title = f"Findet statt: {occurrence.event.title} am {_day(occurrence)}"
    body = f"{_at(occurrence)} findet doch statt."
    _to_involved(occurrence, f"uncancelled:{occurrence.pk}:{_stamp()}", title, body, kind="changed", by=by)


def changed(occurrence: Occurrence, by: Any = None, fields: Iterable[str] = ()) -> None:
    """Zeit oder Ort eines Termins haben sich geändert."""
    end = timezone.localtime(occurrence.ends_at)
    body = f"{occurrence.event.title} findet jetzt am {_when(occurrence)} bis {end:%H:%M} Uhr statt"
    body += f", Ort: {occurrence.place}." if occurrence.place else "."
    title = f"Geändert: {occurrence.event.title}"
    _to_involved(occurrence, f"changed:{occurrence.pk}:{_stamp()}", title, body, kind="changed", by=by)


def location_changed(event: Event, occurrences: list[Occurrence], by: Any = None) -> None:
    """Neuer Ort der Veranstaltung: eine Nachricht je Benutzer, nicht eine je Termin."""
    order = {occurrence.pk: occurrence for occurrence in occurrences}
    rows = (
        Participation.objects.filter(occurrence_id__in=order)
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("person")
        .order_by("occurrence__starts_at", "occurrence_id")
    )
    persons: dict[int, Person] = {}
    found: dict[int, set[int]] = {}
    for row in rows:
        persons[row.person_id] = row.person
        found.setdefault(row.person_id, set()).add(row.occurrence_id)
    per_user: dict[User, set[int]] = {}
    for person_id, person in persons.items():
        for user in recipients(person):
            per_user.setdefault(user, set()).update(found[person_id])
    stamp = _stamp()
    text = f"Neuer Ort für {event.title}: {event.location}." if event.location else ""
    text = text or f"Für {event.title} ist kein Ort mehr angegeben."
    for person_id in guest_mail.guest_ids(persons.values()):
        mine = [occurrence for pk, occurrence in order.items() if pk in found[person_id]]
        guest_mail.notice(persons[person_id], mine, f"Geändert: {event.title}", text)
    for user, ids in per_user.items():
        if user.pk == getattr(by, "pk", None):
            continue
        first = next(occurrence for pk, occurrence in order.items() if pk in ids)
        if len(ids) == 1:
            body = f"{text} Das betrifft den Termin am {_when(first)}."
        else:
            body = f"{text} Das betrifft {len(ids)} Termine, der nächste ist am {_when(first)}."
        _notify_user(
            user,
            f"changed:event:{event.pk}:{stamp}",
            f"Geändert: {event.title}",
            body,
            _url(first),
            kind="changed",
            department=event.department,
        )


def _notify_user(
    user: User, key: str, title: str, body: str, url: str, *, kind: str, department: Department | None
) -> None:
    """Wie ``notify_person``, für gebündelte Nachrichten je Benutzer."""
    notifications.notify(
        user,
        key=f"{key}:{user.pk}",
        kind=kind,
        title=title,
        body=body,
        url=url,
        mail_prefix=branding.effective(department).name,
        department=department,
    )


# Sofort: Nachrücken und Zielgruppe


def promoted(participation: Participation) -> None:
    occurrence, person = participation.occurrence, participation.person
    subject = "Du bist" if _is_self(person) else f"{person.first_name} ist"
    actions = []
    if registration.can_self_unregister(occurrence):
        actions.append(Action(ACTION_UNREGISTER, "Abmelden", {"p": participation.pk}))
    _send(
        person,
        f"promoted:{occurrence.pk}:{person.pk}:{_stamp()}",
        f"Nachgerückt: {occurrence.event.title}",
        f"Ein Platz ist frei geworden: {subject} jetzt für {_at(occurrence)} angemeldet.",
        _url(occurrence),
        kind="promoted",
        department=occurrence.event.department,
        actions=actions,
    )
    guest_mail.notice(
        person,
        [occurrence],
        f"Nachgerückt: {occurrence.event.title}",
        f"Ein Platz ist frei geworden: Du bist jetzt für {_at(occurrence)} angemeldet.",
    )


def off_target(participation: Participation, by: Any = None) -> None:
    """Anmeldung außerhalb einer empfohlenen Zielgruppe: an die Übungsleiter des Termins, ohne solche an die Leitung."""
    occurrence, person = participation.occurrence, participation.person
    department = occurrence.event.department
    rows = (
        Participation.objects.filter(occurrence_id=occurrence.pk, function__isnull=False)
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("person")
    )
    addressees = [row.person for row in rows] or list(_leaders(department))
    body = f"{person.display_name} ist für {_at(occurrence)} angemeldet, gehört aber nicht zur Zielgruppe."
    key = f"off_target:{occurrence.pk}:{person.pk}:{_stamp(participation.registered_at)}"
    for addressee in addressees:
        _send(
            addressee,
            key,
            "Anmeldung außerhalb der Zielgruppe",
            body,
            _url(occurrence),
            kind="off_target",
            department=department,
            exclude=by,
        )


# Sofort: Übungsleiter


def function_changed(participation: Participation, by: Any, action: str) -> None:
    """Jemand anderes teilt die Person ein oder trägt sie aus."""
    occurrence, person = participation.occurrence, participation.person
    own = _is_self(person)
    function = participation.function
    if action == "assigned":
        title = f"Eingeteilt: {occurrence.event.title}"
        subject = "Du bist" if own else f"{person.first_name} ist"
        body = f"{subject} jetzt als {function} für {_at(occurrence)} eingeteilt."
    else:
        title = f"Ausgetragen: {occurrence.event.title}"
        subject = "Du wurdest" if own else f"{person.first_name} wurde"
        body = f"{subject} als {function} für {_at(occurrence)} ausgetragen."
    _send(
        person,
        f"function:{occurrence.pk}:{person.pk}:{action}:{_stamp()}",
        title,
        body,
        _url(occurrence),
        kind="function",
        department=occurrence.event.department,
        exclude=by,
    )


def _ask_for_hours(participation: Participation, *, lead: str = "", exclude: Any = None) -> None:
    """Bitte, die Stunden zu bestätigen; je Termin und Person nur einmal (auch nach einer Vertretung)."""
    occurrence, person = participation.occurrence, participation.person
    if _is_self(person):
        question = f"Warst du bei {_at(occurrence)} als {participation.function} dabei? Bitte bestätige deine Stunden."
    else:
        question = (
            f"War {person.first_name} bei {_at(occurrence)} als {participation.function} dabei? "
            "Bitte bestätige die Stunden."
        )
    _send(
        person,
        f"confirm:{occurrence.pk}:{person.pk}",
        "Stunden bestätigen",
        f"{lead}{question}",
        reverse("my_claims"),
        kind="confirm",
        department=occurrence.event.department,
        actions=[
            Action(ACTION_CONFIRM, "Bestätigen", {"p": participation.pk}),
            Action("adjust", "Anpassen", url=reverse("my_claims")),
        ],
        exclude=exclude,
    )


def handed_over(participation: Participation, previous_person: Person, by: Any = None) -> None:
    """Übertragen oder Vertreten: Wer nicht selbst gehandelt hat, erfährt es. Nach dem Termin bekommt die Vertretung
    stattdessen die Bitte, die Stunden zu bestätigen."""
    occurrence, person = participation.occurrence, participation.person
    function = participation.function
    department = occurrence.event.department
    what = f"bei {_at(occurrence)} als {function}"
    stamp = _stamp()
    if occurrence.ends_at <= timezone.now() and trainers.confirmable(participation):
        who = "Du hast" if _is_self(person) else f"{person.first_name} hat"
        _ask_for_hours(participation, lead=f"{who} {previous_person.display_name} vertreten. ", exclude=by)
    else:
        who = "Du vertrittst" if _is_self(person) else f"{person.first_name} vertritt"
        _send(
            person,
            f"hand_over:{occurrence.pk}:{person.pk}:{stamp}",
            "Vertretung",
            f"{who} {previous_person.display_name} {what}.",
            _url(occurrence),
            kind="hand_over",
            department=department,
            exclude=by,
        )
    whom = "dich" if _is_self(previous_person) else previous_person.first_name
    _send(
        previous_person,
        f"handed_over:{occurrence.pk}:{previous_person.pk}:{stamp}",
        "Vertretung",
        f"{person.display_name} vertritt {whom} {what}.",
        _url(occurrence),
        kind="hand_over",
        department=department,
        exclude=by,
    )


def trainer_missing(occurrence: Occurrence, by: Any = None) -> None:
    """Der letzte abrechnungsrelevante Übungsleiter ist ausgetragen: die Leitung erfährt es sofort, je Ausfall."""
    department = occurrence.event.department
    for person in _leaders(department):
        _send(
            person,
            f"trainer_missing:{occurrence.pk}:{_stamp(occurrence.trainer_missing_since)}",
            "Übungsleiter fehlt",
            f"Für {_at(occurrence)} ist kein Übungsleiter mehr eingeteilt.",
            _url(occurrence),
            kind="trainer_missing",
            department=department,
            exclude=by,
        )


# Sofort: Ferien und Feiertage


def closures_changed(
    cancelled: list[tuple[Occurrence, str, str]], restored: list[tuple[Occurrence, str, str]], by: Any = None
) -> None:
    """Gebündelt je Empfänger und Ferien-Eintrag."""
    _closure_bundle(cancelled, by, "cancelled", "fällt aus", "fallen aus")
    _closure_bundle(restored, by, "changed", "findet wieder statt", "finden wieder statt")


def _closure_bundle(changes: list[tuple[Occurrence, str, str]], by: Any, kind: str, one: str, several: str) -> None:
    if not changes:
        return
    occurrences = {occurrence.pk: (occurrence, entry) for occurrence, entry, _period in changes}
    rows = (
        Participation.objects.filter(occurrence_id__in=occurrences)
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("person")
    )
    persons: dict[int, Person] = {}
    found: dict[int, set[int]] = {}
    for row in rows:
        persons[row.person_id] = row.person
        found.setdefault(row.person_id, set()).add(row.occurrence_id)
    # Gäste per Mail je Termin, mit der Kalenderdatei des Termins.
    for person_id in sorted(guest_mail.guest_ids(persons.values())):
        person = persons[person_id]
        for pk in sorted(found[person_id]):
            occurrence, entry = occurrences[pk]
            title = f"{entry}: {occurrence.event.title} am {_day(occurrence)} {one}"
            guest_mail.notice(person, [occurrence], title, f"{_at(occurrence)} {one}.")
    bundles: dict[tuple[User, str], set[int]] = {}
    for person_id, person in persons.items():
        for user in recipients(person):
            if user.pk == getattr(by, "pk", None):
                continue
            for pk in found[person_id]:
                bundles.setdefault((user, occurrences[pk][1]), set()).add(pk)
    stamp = _stamp()
    for (user, entry), ids in bundles.items():
        affected = [occurrence for pk, (occurrence, _entry) in occurrences.items() if pk in ids]
        affected.sort(key=lambda item: (item.starts_at, item.pk))
        count = len(affected)
        title = f"{entry}: {count} Termin {one}" if count == 1 else f"{entry}: {count} Termine {several}"
        listed = "; ".join(_at(occurrence) for occurrence in affected[:LISTED])
        if count > LISTED:
            listed += f"; und {count - LISTED} weitere"
        departments = {occurrence.event.department for occurrence in affected}
        _notify_user(
            user,
            f"closure:{kind}:{affected[0].pk}:{stamp}",
            title,
            f"{listed}.",
            _url(affected[0]) if count == 1 else reverse("agenda"),
            kind=kind,
            department=departments.pop() if len(departments) == 1 else None,
        )


# Zeitplaner: Anmeldung offen und Anmeldeschluss


def _open_single_occurrences(now: datetime) -> list[Occurrence]:
    """Einzeltermine (ohne Zeitplan) mit offener Anmeldung; wiederkehrende bekommen keine Anmelde-Nachrichten. Ohne
    „Anmeldung öffnet“ erst ``ANNOUNCE_DELAY`` nach dem Anlegen."""
    found = (
        Occurrence.objects.filter(
            _active_organizer(),
            Q(registration_opens_at__isnull=False) | Q(created_at__lte=now - ANNOUNCE_DELAY),
            schedule__isnull=True,
            scheduled_on__isnull=True,
            cancelled_at__isnull=True,
            starts_at__gt=now,
            starts_at__lte=now + OPEN_AHEAD,
        )
        .select_related("event__department")
        .order_by("starts_at", "pk")
    )
    return [occurrence for occurrence in found if registration.window(occurrence, now) == "open"]


def _audience(occurrence: Occurrence, done: set[int]) -> list[Person]:
    """Nicht eingetragene Personen (außer ``done``), die passen und den Termin sehen, dazu Favoriten, die sich selbst
    anmelden dürfen. Nur Personen, die jemand erreicht."""
    base = set(targeting.base_circle(occurrence).values_list("pk", flat=True))
    favorites = set(EventFavorite.objects.filter(event_id=occurrence.event_id).values_list("person_id", flat=True))
    # Auch wer sich abgemeldet hat, wird nicht erneut gefragt.
    present = set(Participation.objects.filter(occurrence=occurrence).values_list("person_id", flat=True))
    reachable = Q(user__is_active=True) | Q(representatives__representative__user__is_active=True)
    persons = list(
        Person.objects.filter(reachable, pk__in=(base | favorites) - present - done).distinct().order_by("pk")
    )
    if not persons:
        return []
    ctx = targeting.MatchContext.build(persons, [occurrence])
    scopes = visibility.trainer_scopes(persons)
    open_to_all = occurrence.event.target_mode == TargetMode.RECOMMENDED
    result = []
    for person in persons:
        matches = targeting.match(occurrence, person, ctx) != targeting.Match.NO
        favorite = open_to_all and person.pk in favorites
        if matches or (favorite and visibility.person_sees(occurrence, person, ctx, scopes, set())):
            result.append(person)
    return result


def _sent_persons(kind: str, occurrence: Occurrence, since: datetime | None = None) -> set[int]:
    """Personen, über die für den Termin schon eine Nachricht dieser Art rausging."""
    keys = SentNotification.objects.filter(key__startswith=f"{kind}:{occurrence.pk}:")
    if since is not None:
        keys = keys.filter(created_at__gte=since)
    return {int(key.split(":")[2]) for key in keys.values_list("key", flat=True)}


def _register_action(occurrence: Occurrence, person: Person, asks: bool) -> Action:
    """Aktion „Anmelden“; ``asks`` (``registration.has_questions``, einmal je Termin): Mit Angaben öffnet sie die
    Anmeldeseite."""
    data = {"o": occurrence.pk, "p": person.pk}
    if asks:
        url = reverse("occurrence_register", args=[occurrence.pk, person.pk])
        return Action(ACTION_REGISTER, "Anmelden", data, url=url)
    return Action(ACTION_REGISTER, "Anmelden", data)


def _closes_text(moment: datetime) -> str:
    local = timezone.localtime(moment)
    return f"{formats.date_format(local, 'D, d.m.')} um {local:%H:%M} Uhr"


def notify_registration_open(now: datetime | None = None) -> None:
    """Einzeltermine: sobald die Anmeldung offen ist, je Person einmal."""
    now = now or timezone.now()
    for occurrence in _open_single_occurrences(now):
        closes = occurrence.registration_closes_at
        asks = registration.has_questions(occurrence.event)
        for person in _audience(occurrence, _sent_persons("registration_open", occurrence)):
            body = f"Die Anmeldung zu {_at(occurrence)} ist offen"
            body += f", bis {_closes_text(closes)}." if closes else "."
            if not _is_self(person):
                body = f"Für {person.first_name}: {body}"
            _send(
                person,
                f"registration_open:{occurrence.pk}:{person.pk}",
                f"Anmeldung offen: {occurrence.event.title}",
                body,
                _url(occurrence),
                kind="registration_open",
                department=occurrence.event.department,
                actions=[_register_action(occurrence, person, asks)],
            )


def notify_deadlines(now: datetime | None = None) -> None:
    """Etwa 24 Stunden vor dem Anmeldeschluss (ohne Schluss: vor dem Beginn) an alle, die noch fehlen."""
    now = now or timezone.now()
    for occurrence in _open_single_occurrences(now):
        closes = occurrence.registration_closes_at or occurrence.starts_at
        if closes > now + DEADLINE_AHEAD:
            continue
        done = _sent_persons("deadline", occurrence)
        done |= _sent_persons("registration_open", occurrence, since=now - DEADLINE_QUIET)
        asks = registration.has_questions(occurrence.event)
        for person in _audience(occurrence, done):
            subject = "Du bist" if _is_self(person) else f"{person.first_name} ist"
            _send(
                person,
                f"deadline:{occurrence.pk}:{person.pk}",
                f"Nur noch kurz: {occurrence.event.title}",
                f"Die Anmeldung zu {_at(occurrence)} schließt am {_closes_text(closes)}. "
                f"{subject} noch nicht angemeldet.",
                _url(occurrence),
                kind="deadline",
                department=occurrence.event.department,
                actions=[_register_action(occurrence, person, asks)],
            )


# Zeitplaner: Stunden und fehlende Übungsleiter


def notify_confirm_hours(now: datetime | None = None) -> None:
    """Nach dem Ende des Termins: abrechnungsrelevante Funktionen, deren Stunden noch offen sind."""
    now = now or timezone.now()
    rows = Participation.objects.filter(
        function__is_billable=True,
        status=REGISTERED,
        confirmed_at__isnull=True,
        occurrence__cancelled_at__isnull=True,
        occurrence__ends_at__lte=now,
        occurrence__ends_at__gte=now - CONFIRM_LOOKBACK,
    ).select_related("occurrence__event__department", "person", "function")
    asked: dict[int, set[int]] = {}
    for participation in rows:
        occurrence = participation.occurrence
        if occurrence.pk not in asked:
            asked[occurrence.pk] = _sent_persons("confirm", occurrence)
        if participation.person_id not in asked[occurrence.pk] and not locked_reason(participation):
            _ask_for_hours(participation)


def notify_trainer_missing(now: datetime | None = None) -> None:
    """Zwei Tage vorher, wenn noch immer kein abrechnungsrelevanter Übungsleiter eingeteilt ist; je Termin einmal."""
    now = now or timezone.now()
    staffed = Participation.objects.filter(function__is_billable=True).exclude(status__in=INACTIVE_STATUSES)
    due = (
        Occurrence.objects.filter(
            _active_organizer(),
            trainer_missing_since__isnull=False,
            cancelled_at__isnull=True,
            starts_at__gt=now,
            starts_at__lte=now + TRAINER_MISSING_AHEAD,
        )
        .exclude(pk__in=staffed.values("occurrence_id"))
        .select_related("event__department")
    )
    for occurrence in due:
        department = occurrence.event.department
        for person in _leaders(department):
            _send(
                person,
                f"trainer_missing_reminder:{occurrence.pk}",
                "Noch kein Übungsleiter",
                f"Für {_at(occurrence)} ist noch kein Übungsleiter eingeteilt.",
                _url(occurrence),
                kind="trainer_missing",
                department=department,
            )


# Knöpfe an Push-Benachrichtigungen


def action_register(user: User, data: dict[str, Any]) -> ActionResult:
    occurrence = Occurrence.objects.select_related("event__department").filter(pk=data.get("o", 0)).first()
    person = Person.objects.filter(pk=data.get("p", 0)).first()
    if occurrence is None or person is None:
        return ActionResult(False, FAILED, reverse("agenda"))
    title = occurrence.event.title
    page = reverse("occurrence_register", args=[occurrence.pk, person.pk])
    try:
        registration.check_register(occurrence, person, user)
        if registration.answers_form(occurrence.event, person).has_questions:
            return ActionResult(False, "Für die Anmeldung brauchen wir noch Angaben.", page)
        participation = registration.register(occurrence, person, user, answers={})
    except Http404, PermissionDenied:
        return ActionResult(False, FAILED, reverse("agenda"))
    except registration.RegistrationError as error:
        return ActionResult(False, str(error), _url(occurrence))
    except ValidationError as error:
        return ActionResult(False, " ".join(error.messages), page)
    if participation.status == ParticipationStatus.WAITLIST:
        return ActionResult(True, f"{person.first_name} steht auf der Warteliste für {title}.")
    return ActionResult(True, f"{person.first_name} ist für {title} angemeldet.")


def _own_participation(user: User, data: dict[str, Any]) -> Participation | None:
    """Teilnahme der eigenen oder einer vertretenen Person."""
    own = [person.pk for person in visibility.own_persons(user)]
    rows = Participation.objects.select_related("occurrence__event__department", "person", "function")
    return rows.filter(pk=data.get("p", 0), person_id__in=own).first()


def action_unregister(user: User, data: dict[str, Any]) -> ActionResult:
    participation = _own_participation(user, data)
    if participation is None:
        return ActionResult(False, FAILED, reverse("agenda"))
    occurrence, name = participation.occurrence, participation.person.first_name
    if not participation.is_active:
        return ActionResult(True, f"{name} ist schon abgemeldet.")
    try:
        registration.unregister(participation, user)
    except Http404, PermissionDenied:
        return ActionResult(False, FAILED, reverse("agenda"))
    except registration.RegistrationError as error:
        return ActionResult(False, str(error), _url(occurrence))
    return ActionResult(True, f"{name} ist von {occurrence.event.title} abgemeldet.")


def action_confirm_hours(user: User, data: dict[str, Any]) -> ActionResult:
    participation = _own_participation(user, data)
    if participation is None:
        return ActionResult(False, FAILED, reverse("my_claims"))
    if participation.confirmed_at is not None:
        return ActionResult(True, "Die Stunden sind schon bestätigt.")
    minutes = trainers.default_minutes(participation.occurrence)
    try:
        trainers.confirm(participation, minutes, user)
    except PermissionDenied:
        return ActionResult(False, FAILED, reverse("my_claims"))
    except trainers.TrainerError as error:
        return ActionResult(False, str(error), reverse("my_claims"))
    return ActionResult(True, f"Danke, {participation.occurrence.event.title} ist bestätigt ({minutes} Minuten).")


# Anmelden (``EventsConfig.ready``)


def register_jobs() -> None:
    # „Anmeldung offen“ vor der Erinnerung: Wer die Ankündigung gerade bekam, wird nicht gleich erinnert.
    for job in (notify_registration_open, notify_deadlines, notify_confirm_hours, notify_trainer_missing):
        scheduler.register_periodic(job)


def register_hooks() -> None:
    hooks.connect("cancelled", cancelled)
    hooks.connect("uncancelled", uncancelled)
    hooks.connect("changed", changed)
    hooks.connect("location_changed", location_changed)
    hooks.connect("promoted", promoted)
    hooks.connect("off_target", off_target)
    hooks.connect("function_changed", function_changed)
    hooks.connect("handed_over", handed_over)
    hooks.connect("trainer_missing", trainer_missing)
    hooks.connect("closures_changed", closures_changed)
    hooks.connect("guest_added", guest_mail.added)


def register_actions() -> None:
    notifications.register_action(ACTION_REGISTER, action_register)
    notifications.register_action(ACTION_UNREGISTER, action_unregister)
    notifications.register_action(ACTION_CONFIRM, action_confirm_hours)
