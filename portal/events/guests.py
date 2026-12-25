"""Gäste: Personen mit der Rolle Gast beim Veranstalter (Spec 6.11, Vereinsportal-Entwurf 5.5).

- Ein Gast hat **keinen Benutzer**. Rumpf- und Kontaktdaten stehen an der Person, Heimatverein, Notfallkontakt,
  Erziehungsberechtigte (Freitext) und die Zustimmung zum Datenschutzhinweis in ``GuestProfile``, abgefragte
  Abteilungsfelder im Abteilungsprofil des Veranstalters.
- **Eintragen** (``add_guest``) dürfen, wer den Termin leitet (``participants.can_lead``), nur bei „Gäste willkommen“.
  Der Gast ist sofort angemeldet, als Ausnahme: auch nach dem Anmeldeschluss, außerhalb der Zielgruppe und über die
  Höchstzahl. Die eintragende Person bestätigt die Zustimmung des Gastes zum Datenschutzhinweis.
- **Daten ändern** (``update_guest``) dürfen Leitung und Administration des Veranstalters einer Teilnahme des Gastes
  und Übungsleiter, die einen seiner Termine leiten – eine Ausnahme zu „Abteilungen ändern keine Rumpfdaten“. Sobald
  die Person Vereinsmitglied ist oder einen Benutzer hat, pflegt der Verein bzw. die Person selbst die Daten.
- **Gast wird Mitglied** (``end_guest``, aus dem angenommenen Mitgliedsantrag): Rollen Gast und Gastdaten enden.
- **Personen der Abteilung** umfassen Gäste mit Teilnahme an ihren Veranstaltungen (``department_guests``, angemeldet
  bei ``rights.register_department_persons``).

- **Anmeldelink** (``signup``): öffentlich je Veranstaltung (``signup_link``, neu mit ``renew_signup_link``). Jede
  Anmeldung legt eine **neue** Person an – nie eine Zuordnung zu vorhandenen, auch nicht bei gleicher E-Mail-Adresse.
  Die Teilnahmen sind „unbestätigt“ (``ParticipationStatus.PENDING``) und zählen nirgends mit, bis der Gast auf
  seiner Gast-Seite per POST bestätigt (``confirm``); unbestätigte Gäste vom Anmeldelink (``via_link``) löscht
  ``cleanup_unconfirmed`` nach 24 Stunden. Spam-Schutz: Honeypot im Formular, höchstens ``SIGNUP_LIMIT``
  Anmeldungen je IP-Adresse und Stunde (``GuestSignupLog`` mit Hash der Adresse). Ohne Datenschutzhinweis am Verein
  ist der Link nicht nutzbar.
- **Gast-Seite** (Schlüssel ``GuestProfile.token`` statt Benutzer): Termine, absagen bis zum Anmeldeschluss
  (``cancel``), weitere offene Termine (``register_further``), eigene Daten (``update_own``, protokolliert ohne
  Handelnden), Abschnitte anderer Apps (``register_guest_page_section``). Mails an Gäste: ``guest_mail``.

Anlegen und Ändern werden mit Bezug auf die Person protokolliert. Nach dem Eintragen meldet der Haken
``guest_added`` (``participation``, ``by``) das Ereignis, z. B. für die Mail an den Gast.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, QuerySet, Subquery
from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import Invitation
from portal.club.models import Club, Department
from portal.core import audit
from portal.core.models import Area
from portal.people import fields as people_fields
from portal.people import rights
from portal.people import services as people_services
from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)

from . import guest_mail, hooks, registration, targeting
from .models import (
    Event,
    GuestProfile,
    GuestSignupLog,
    Occurrence,
    Participation,
    ParticipationStatus,
    new_guest_token,
)
from .participants import can_lead

PERSON_FIELDS = ("first_name", "last_name", "birth_date", "gender", "email", "phone")
PROFILE_FIELDS = ("home_club", "emergency_contact", "guardians")
NOT_WELCOME = "Bei dieser Veranstaltung sind keine Gäste vorgesehen."
CONSENT_MISSING = "Bitte bestätige, dass der Gast mit dem Datenschutzhinweis einverstanden ist."
ACTIVE_STATUSES = (ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST)


def is_guest(person: Person) -> bool:
    """Hat die Person die Rolle Gast (bei irgendeinem Veranstalter)?"""
    return RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST).exists()


def editable_ids(person_ids: Iterable[int]) -> set[int]:
    """IDs der Personen, deren Daten als Gastdaten gepflegt werden: mit Gastdaten und ohne jeden anderen Bezug – keine
    Vereins- oder Abteilungsmitgliedschaft, kein Benutzer, keine offene Einladung, keine andere Rolle als Gast und
    niemand, den die Person vertritt. Sonst pflegen Verein bzw. Person die Daten. Eine Abfrage. Für das automatische
    Löschen gilt die strengere Prüfung ``_bound_ids``."""
    return set(
        Person.objects.filter(pk__in=list(person_ids), guest_profile__isnull=False, user__isnull=True)
        .exclude(pk__in=ClubMembership.objects.values("person_id"))
        .exclude(pk__in=DepartmentMembership.objects.values("person_id"))
        .exclude(pk__in=RoleAssignment.objects.exclude(kind=RoleKind.GUEST).values("person_id"))
        .exclude(pk__in=Representation.objects.values("representative_id"))
        .exclude(pk__in=Invitation.objects.filter(accepted_at__isnull=True).values("person_id"))
        .values_list("pk", flat=True)
    )


def can_add_guest(user: Any, occurrence: Occurrence) -> bool:
    """„Gast eintragen“ anbieten: bei „Gäste willkommen“, nicht abgesagt, für alle, die den Termin leiten."""
    return occurrence.event.guests_welcome and not occurrence.is_cancelled and can_lead(user, occurrence)


def can_edit_guest(user: Any, person: Person) -> bool:
    """Gastdaten ändern: Leitung/Administration des Veranstalters einer aktiven Teilnahme des Gastes (angemeldet oder
    Warteliste; unbestätigte und abgemeldete zählen nicht) oder wer einen dieser Termine leitet (``can_lead``, für
    Übungsleiter also bis 14 Tage nach dem Termin)."""
    if rights.person_of(user) is None or person.pk not in editable_ids([person.pk]):
        return False
    occurrences = Occurrence.objects.filter(
        participations__person=person, participations__status__in=ACTIVE_STATUSES
    ).select_related("event__department")
    return any(can_lead(user, occurrence) for occurrence in occurrences.distinct())


def _clean_person(data: dict[str, Any]) -> dict[str, Any]:
    values = {name: data[name] for name in PERSON_FIELDS if name in data}
    for name in ("first_name", "last_name", "email", "phone", "gender"):
        if name in values:
            values[name] = (values[name] or "").strip()
    return values


def _clean_profile(data: dict[str, Any]) -> dict[str, Any]:
    return {name: (data[name] or "").strip() for name in PROFILE_FIELDS if name in data}


REQUIRED_PERSON_FIELDS = (("first_name", "Vorname"), ("last_name", "Nachname"), ("birth_date", "Geburtsdatum"))


def _require_name(values: dict[str, Any], *, own: bool = False) -> None:
    """Vorname, Nachname und Geburtsdatum sind bei Gästen Pflicht (Ruling R5: Zielgruppen nach Alter, Minderjährige)."""
    missing = [label for name, label in REQUIRED_PERSON_FIELDS if not values.get(name)]
    if missing:
        listed = " und ".join([", ".join(missing[:-1]), missing[-1]]) if len(missing) > 1 else missing[0]
        raise ValidationError(f"Bitte gib {listed} an." if own else f"Bitte gib {listed} des Gastes an.")


def _current(person: Person) -> dict[str, Any]:
    return {name: getattr(person, name) for name, _label in REQUIRED_PERSON_FIELDS}


def _labels() -> dict[str, str]:
    return audit.labels_for(GuestProfile, PROFILE_FIELDS)


def add_guest(occurrence: Occurrence, data: dict[str, Any], by: Any) -> Participation:
    """Neuen Gast anlegen und sofort eintragen: Person (``PERSON_FIELDS``), Rolle Gast beim Veranstalter, Gastdaten
    (``PROFILE_FIELDS``, ``consent`` muss wahr sein) und Teilnahme als Ausnahme mit ``answers`` und ``note``.
    Ohne Recht ``PermissionDenied``, ohne „Gäste willkommen“ oder bei abgesagtem Termin ``RegistrationError``, bei
    fehlenden oder ungültigen Angaben ``ValidationError``; dann wird nichts gespeichert."""
    occurrence = Occurrence.objects.select_related("event__department").get(pk=occurrence.pk)
    event = occurrence.event
    if not can_lead(by, occurrence):
        raise PermissionDenied
    if not event.guests_welcome:
        raise registration.RegistrationError(NOT_WELCOME)
    if occurrence.is_cancelled:
        raise registration.RegistrationError("Der Termin ist abgesagt.")
    person_values = _clean_person(data)
    _require_name(person_values)
    if not data.get("consent"):
        raise ValidationError(CONSENT_MISSING)
    profile_values = _clean_profile(data)
    with transaction.atomic():
        person = people_services.create_person(person_values, by, how="Gast")
        people_services.assign_guest_role(person, event.department, by, how=f"eingetragen für „{occurrence}“")
        profile = GuestProfile.objects.create(person=person, consent_at=timezone.now(), **profile_values)
        changes = audit.diff({}, audit.snapshot(profile, PROFILE_FIELDS), _labels())
        changes["Datenschutzhinweis zugestimmt am"] = [None, "bestätigt durch die eintragende Person"]
        audit.log(
            Area.EVENTS,
            "guest_create",
            f"Gast „{person}“ für Termin „{occurrence}“ angelegt",
            actor=by,
            person_id=person.pk,
            changes=changes,
        )
        participation = registration.register(
            occurrence,
            person,
            by,
            answers=data.get("answers") or {},
            exception=True,
            note=data.get("note") or "",
        )
        hooks.emit("guest_added", participation=participation, by=by)
    return participation


def update_guest(person: Person, data: dict[str, Any], by: Any) -> Person:
    """Rumpf- und Kontaktdaten (``PERSON_FIELDS``) und Gastdaten (``PROFILE_FIELDS``) ändern, soweit in ``data``.
    Ohne Recht (``can_edit_guest``) ``PermissionDenied``; Vor-, Nachname und Geburtsdatum bleiben Pflicht."""
    if not can_edit_guest(by, person):
        raise PermissionDenied
    person_values = _clean_person(data)
    _require_name({**_current(person), **person_values})
    profile_values = _clean_profile(data)
    with transaction.atomic():
        if person_values:
            people_services.update_person(person, person_values, by, fields=tuple(person_values), how="Gast")
        profile = GuestProfile.objects.select_for_update().get(person=person)
        names = list(profile_values)
        before = audit.snapshot(profile, names)
        for name, value in profile_values.items():
            setattr(profile, name, value)
        changes = audit.diff(before, audit.snapshot(profile, names), _labels())
        if changes:
            profile.save(update_fields=names)
            audit.log(
                Area.EVENTS,
                "guest_update",
                f"Gastdaten von „{person}“ geändert",
                actor=by,
                person_id=person.pk,
                changes=changes,
            )
    return person


END_GUEST_HOW = "Mitglied geworden"


def end_guest(person: Person, by: Any) -> bool:
    """Die Person wird Mitglied (angenommener Mitgliedsantrag): Alle Rollen Gast enden, die Gastdaten samt Schlüssel
    der Gast-Seite werden gelöscht (wie beim Ablauf der Rolle in ``cleanup``); Teilnahmen und Abteilungsprofile
    bleiben, ab jetzt pflegt der Verein die Daten. Protokolliert mit Bezug auf die Person. Liefert, ob die Person Gast
    war bzw. Gastdaten hatte."""
    roles = list(RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST).select_related("department"))
    with transaction.atomic():
        for role in roles:
            people_services.remove_role(role, by, how=END_GUEST_HOW)
        dropped = GuestProfile.objects.filter(person=person).delete()[0]
        if dropped:
            audit.log(
                Area.EVENTS,
                "guest_data_delete",
                f"Gastdaten von {person} gelöscht ({END_GUEST_HOW})",
                actor=by,
                person_id=person.pk,
            )
    return bool(roles or dropped)


def profile_of(person: Person) -> GuestProfile | None:
    return GuestProfile.objects.filter(person=person).first()


def department_guests(department: Department) -> QuerySet[Person]:
    """Gäste der Abteilung: Personen mit der Rolle Gast bei der Abteilung und einer Teilnahme (angemeldet oder
    Warteliste) an einer ihrer Veranstaltungen (für ``rights.department_persons``)."""
    participations = Participation.objects.filter(
        occurrence__event__department=department,
        status__in=[ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST],
        person__role_assignments__kind=RoleKind.GUEST,
        person__role_assignments__department=F("occurrence__event__department"),
    )
    return Person.objects.filter(pk__in=participations.values("person_id"))


# Öffentlicher Anmeldelink (Double-Opt-in)

SIGNUP_LIMIT = 10
SIGNUP_WINDOW = timedelta(hours=1)
PENDING_KEEP = timedelta(hours=24)
SIGNUP_LOG_KEEP = timedelta(days=1)
SIGNUP_SHOWN = 60
EMAIL_MISSING = "Bitte gib deine E-Mail-Adresse an, damit du die Anmeldung bestätigen kannst."
CONSENT_SELF_MISSING = "Bitte bestätige, dass du mit dem Datenschutzhinweis einverstanden bist."
NO_OCCURRENCE = "Bitte wähle mindestens einen Termin."
TOO_MANY = "Von deinem Anschluss kamen zu viele Anmeldungen. Bitte versuche es in einer Stunde noch einmal."
UNAVAILABLE = "Anmeldung derzeit nicht möglich"


class SignupLimitError(ValidationError):
    """Zu viele Anmeldungen von dieser IP-Adresse in der letzten Stunde."""


def _absolute(path: str) -> str:
    return settings.BASE_URL + path


def signup_link(event: Event) -> str:
    """Absoluter Anmeldelink der Veranstaltung; erzeugt den Schlüssel beim ersten Aufruf."""
    if not event.guest_token:
        event.guest_token = new_guest_token()
        Event.objects.filter(pk=event.pk, guest_token="").update(guest_token=event.guest_token)
        event.guest_token = Event.objects.values_list("guest_token", flat=True).get(pk=event.pk)
    return _absolute(reverse("guest_signup", args=[event.guest_token]))


def renew_signup_link(event: Event, by: Any) -> str:
    """Neuen Anmeldelink erzeugen; der alte gilt nicht mehr (Gast-Seiten bleiben gültig). Protokolliert."""
    event.guest_token = new_guest_token()
    Event.objects.filter(pk=event.pk).update(guest_token=event.guest_token)
    audit.log(Area.EVENTS, "guest_link_renew", f"Neuer Anmeldelink für Gäste: „{event}“", actor=by)
    return _absolute(reverse("guest_signup", args=[event.guest_token]))


def event_for_token(token: str) -> Event | None:
    if not token:
        return None
    return Event.objects.select_related("department").filter(guest_token=token).first()


def signup_problem(event: Event) -> str:
    """Warum der Anmeldelink gerade nicht nutzbar ist (leer: nutzbar). Für die Leitung auf der Veranstaltung."""
    if not event.guests_welcome:
        return "„Gäste willkommen“ ist ausgeschaltet."
    if event.department is not None and not event.department.is_active:
        return "Die Abteilung ist deaktiviert."
    if not Club.load().guest_privacy_text.strip():
        return "Es fehlt der Datenschutzhinweis für Gäste (unter „Verein“ → „Allgemein“)."
    return ""


def signup_occurrences(event: Event, now: Any = None) -> list[Occurrence]:
    """Termine für die Anmeldung als Gast: kommend, nicht abgesagt, Anmeldezeitraum offen."""
    now = now or timezone.now()
    found = Occurrence.objects.select_related("event__department").filter(
        event=event, cancelled_at__isnull=True, ends_at__gt=now
    )
    return [item for item in found.order_by("starts_at", "pk") if registration.window(item, now) == "open"][
        :SIGNUP_SHOWN
    ]


def ip_hash(ip: str | None) -> str:
    """SHA-256 der IP-Adresse mit dem geheimen Schlüssel: zählbar, aber nicht zurückzurechnen."""
    return hashlib.sha256(f"{settings.SECRET_KEY}:guest-signup:{ip or ''}".encode()).hexdigest()


def is_rate_limited(ip: str | None, now: Any = None) -> bool:
    now = now or timezone.now()
    recent = GuestSignupLog.objects.filter(ip_hash=ip_hash(ip), created_at__gte=now - SIGNUP_WINDOW)
    return recent.count() >= SIGNUP_LIMIT


def signup(event: Event, data: dict[str, Any], *, ip: str | None) -> Person:
    """Anmeldung über den Anmeldelink: legt **immer eine neue Person** an (keine Zuordnung zu vorhandenen, auch nicht
    bei gleicher E-Mail-Adresse), mit Rolle Gast beim Veranstalter, Gastdaten (Zustimmung jetzt) und unbestätigten
    Teilnahmen an ``data["occurrences"]`` (Angaben ``answers``, ``note``). Danach geht „Bitte bestätigen“ an die
    Adresse. Fehler als ``ValidationError`` (zu viele Anmeldungen: ``SignupLimitError``); dann wird nichts
    gespeichert."""
    if signup_problem(event):
        raise ValidationError(UNAVAILABLE)
    if is_rate_limited(ip):
        raise SignupLimitError(TOO_MANY)
    person_values = _clean_person(data)
    _require_name(person_values, own=True)
    if not person_values.get("email"):
        raise ValidationError(EMAIL_MISSING)
    if not data.get("consent"):
        raise ValidationError(CONSENT_SELF_MISSING)
    wanted = list(data.get("occurrences") or [])
    if not wanted:
        raise ValidationError(NO_OCCURRENCE)
    ids = {item.pk if isinstance(item, Occurrence) else int(item) for item in wanted}
    occurrences = list(Occurrence.objects.filter(pk__in=ids, event=event).order_by("starts_at", "pk"))
    if len(occurrences) != len(ids):
        raise ValidationError("Diesen Termin gibt es nicht (mehr).")
    profile_values = _clean_profile(data)
    errors: list[str] = []
    with transaction.atomic():
        person = people_services.create_person(person_values, None, how="Gast über den Anmeldelink")
        people_services.assign_guest_role(person, event.department, None, how=f"Anmeldelink „{event}“")
        profile = GuestProfile.objects.create(person=person, consent_at=timezone.now(), via_link=True, **profile_values)
        changes = audit.diff({}, audit.snapshot(profile, PROFILE_FIELDS), _labels())
        changes["Datenschutzhinweis zugestimmt am"] = [None, "bei der Anmeldung über den Anmeldelink"]
        audit.log(
            Area.EVENTS,
            "guest_signup",
            f"Gast „{person}“ über den Anmeldelink für „{event}“ angemeldet (unbestätigt)",
            actor=None,
            person_id=person.pk,
            changes=changes,
        )
        for occurrence in occurrences:
            try:
                registration.register_guest(
                    occurrence, person, answers=data.get("answers") or {}, note=data.get("note") or "", pending=True
                )
            except registration.RegistrationError as error:
                errors.append(str(error))
            except ValidationError as error:
                errors.extend(message for message in error.messages if message not in errors)
        if errors:
            transaction.set_rollback(True)
        else:
            GuestSignupLog.objects.create(ip_hash=ip_hash(ip))
            department = event.department
            transaction.on_commit(lambda: guest_mail.confirm_request(person, occurrences, department))
    if errors:
        raise ValidationError(errors)
    return person


# Gast-Seite


def profile_for_token(token: str) -> GuestProfile | None:
    if not token:
        return None
    return GuestProfile.objects.select_related("person").filter(token=token).first()


def page_department(profile: GuestProfile) -> Department | None:
    """Branding der Gast-Seite: Veranstalter der Rolle Gast (bei mehreren der erste)."""
    role = (
        RoleAssignment.objects.filter(person_id=profile.person_id, kind=RoleKind.GUEST)
        .select_related("department")
        .order_by("pk")
        .first()
    )
    return role.department if role is not None else None


def needs_confirmation(profile: GuestProfile) -> bool:
    """Wartet die Anmeldung über den Anmeldelink noch auf die Bestätigung?"""
    if profile.confirmed_at is not None:
        return False
    return Participation.objects.filter(person_id=profile.person_id, status=ParticipationStatus.PENDING).exists()


def page_open(profile: GuestProfile) -> bool:
    """Gilt die Gast-Seite noch (Ruling R18)? Nur, solange die Daten der Person als Gastdaten gepflegt werden
    (``editable_ids``). Ist sie inzwischen Mitglied, hat einen Benutzer, eine offene Einladung oder eine andere Rolle,
    zeigt die Seite nur den Hinweis, sich im Portal anzumelden – ohne Termine, Daten oder Aktionen."""
    return profile.person_id in editable_ids([profile.person_id])


def guest_organizer_q(person_id: int, prefix: str = "occurrence__event__") -> Q:
    """Filter auf Veranstaltungen der Veranstalter, bei denen die Person (noch) die Rolle Gast hat; ``prefix`` führt
    vom gefilterten Modell zur Veranstaltung."""
    departments = set(
        RoleAssignment.objects.filter(person_id=person_id, kind=RoleKind.GUEST).values_list("department_id", flat=True)
    )
    query = Q(**{f"{prefix}department_id__in": [item for item in departments if item is not None]})
    if None in departments:
        query |= Q(**{f"{prefix}department__isnull": True})
    return query


# Weitere Abschnitte der Gast-Seite, die andere Apps anmelden (Etappe 4: Einwilligungen); ``events`` kennt sie nicht.
# ``render(request, profile)`` liefert fertiges HTML oder ``None``, ``handle(request, profile)`` behandelt einen POST
# des eigenen Abschnitts (eindeutiges Feld im Formular) und liefert die Antwort, sonst ``None``. Beide werden nur
# aufgerufen, solange die Gast-Seite gilt (``page_open``).
SectionRender = Callable[[HttpRequest, GuestProfile], str | None]
SectionHandle = Callable[[HttpRequest, GuestProfile], HttpResponse | None]
_page_sections: list[tuple[SectionRender, SectionHandle]] = []


def register_guest_page_section(render: SectionRender, handle: SectionHandle) -> None:
    """Abschnitt der Gast-Seite anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if (render, handle) not in _page_sections:
        _page_sections.append((render, handle))


def page_sections(request: HttpRequest, profile: GuestProfile) -> list[str]:
    """HTML der angemeldeten Abschnitte; gilt die Seite nicht mehr, keine."""
    if not page_open(profile):
        return []
    return [html for render, _handle in list(_page_sections) if (html := render(request, profile))]


def handle_page_section(request: HttpRequest, profile: GuestProfile) -> HttpResponse | None:
    """POST an den zuständigen Abschnitt weitergeben; gilt die Seite nicht mehr, 404."""
    if not page_open(profile):
        raise Http404
    for _render, handle in list(_page_sections):
        if (response := handle(request, profile)) is not None:
            return response
    return None


def page_participations(profile: GuestProfile) -> list[Participation]:
    """Kommende Teilnahmen des Gastes ohne Funktion bei Veranstaltern, bei denen er Gast ist, die nächste zuerst (die
    Gast-Seite zeigt auch unbestätigte). Gilt die Seite nicht mehr (``page_open``), keine."""
    if not page_open(profile):
        return []
    rows = (
        Participation.objects.filter(person_id=profile.person_id, function__isnull=True)
        .filter(guest_organizer_q(profile.person_id))
        .select_related("occurrence__event__department")
    )
    now = timezone.now()
    upcoming = [row for row in rows if row.occurrence.ends_at > now]
    upcoming.sort(key=lambda row: (row.occurrence.starts_at, row.pk))
    return upcoming


def can_cancel(participation: Participation) -> bool:
    if participation.status == ParticipationStatus.PENDING:
        return True
    if participation.status not in (ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST):
        return False
    return registration.can_self_unregister(participation.occurrence)


def _further_candidates(person: Person) -> QuerySet[Occurrence]:
    """Kommende, nicht abgesagte Termine der Veranstaltungen, zu denen der Gast angemeldet ist, bei „Gäste
    willkommen“ und aktivem Veranstalter, ohne aktive Teilnahme des Gastes."""
    events = Participation.objects.filter(person=person).values("occurrence__event_id")
    return (
        Occurrence.objects.select_related("event__department")
        .filter(event_id__in=events, event__guests_welcome=True, cancelled_at__isnull=True, ends_at__gt=timezone.now())
        .exclude(event__department__is_active=False)
        .exclude(
            Exists(Participation.objects.filter(occurrence=OuterRef("pk"), person=person, status__in=ACTIVE_STATUSES))
        )
        .order_by("starts_at", "pk")
    )


def further_occurrences(profile: GuestProfile) -> list[Occurrence]:
    """Weitere offene Termine der Veranstaltungen, zu denen der Gast angemeldet ist: Anmeldezeitraum offen, nicht
    abgesagt, ohne aktive Teilnahme und passend zur Zielgruppe (``registration.check_guest_register``). Ein
    gemeinsamer ``MatchContext`` für alle Kandidaten: feste Zahl Abfragen, unabhängig von der Zahl der Termine."""
    if not page_open(profile):
        return []
    person = profile.person
    candidates = list(_further_candidates(person)[: SIGNUP_SHOWN * 2])
    ctx = targeting.MatchContext.build([person], candidates)
    result = []
    for occurrence in candidates:
        try:
            registration.check_guest_register(occurrence, person, ctx=ctx, check_active=False)
        except registration.RegistrationError:
            continue
        result.append(occurrence)
        if len(result) >= SIGNUP_SHOWN:
            break
    return result


def confirm(profile: GuestProfile) -> list[Participation]:
    """„Anmeldung bestätigen“ (nur per POST): ``confirmed_at`` setzen und die unbestätigten Teilnahmen in Reihenfolge
    der Anmeldung übernehmen (angemeldet oder Warteliste). Danach „Angemeldet“ mit Kalenderdatei. Ein zweites
    Bestätigen ändert nichts. Gilt die Seite nicht mehr (``page_open``), 404."""
    if not page_open(profile):
        raise Http404
    with transaction.atomic():
        profile = GuestProfile.objects.select_for_update().select_related("person").get(pk=profile.pk)
        if not needs_confirmation(profile):
            return []
        profile.confirmed_at = timezone.now()
        profile.save(update_fields=["confirmed_at"])
        person = profile.person
        audit.log(
            Area.EVENTS,
            "guest_confirm",
            f"Gast „{person}“ hat die Anmeldung bestätigt (Gast-Seite)",
            actor=None,
            person_id=person.pk,
        )
        pending = Participation.objects.filter(person=person, status=ParticipationStatus.PENDING).order_by(
            "registered_at", "pk"
        )
        done = [registration.confirm_pending(row) for row in pending]
        rows = list(
            Participation.objects.filter(pk__in=[row.pk for row in done])
            .select_related("occurrence__event__department")
            .order_by("occurrence__starts_at", "pk")
        )
        transaction.on_commit(lambda: guest_mail.registered(person, rows))
    return rows


def _own_row(profile: GuestProfile, participation_id: Any) -> Participation:
    """Eigene Teilnahme ohne Funktion bei einem Veranstalter, bei dem die Person Gast ist; sonst und bei nicht mehr
    gültiger Seite 404."""
    if not page_open(profile):
        raise Http404
    try:
        pk = int(participation_id)
    except TypeError, ValueError:
        raise Http404 from None
    row = (
        Participation.objects.filter(pk=pk, person_id=profile.person_id, function__isnull=True)
        .filter(guest_organizer_q(profile.person_id))
        .first()
    )
    if row is None:
        raise Http404
    return row


def cancel(profile: GuestProfile, participation_id: Any) -> Participation:
    """Absagen über die Gast-Seite; fremde Teilnahmen 404, nach dem Anmeldeschluss ``RegistrationError``."""
    row = _own_row(profile, participation_id)
    registration.unregister_guest(row)
    row.refresh_from_db()
    return row


def register_further(profile: GuestProfile, occurrence_id: Any) -> Participation:
    """Weiteren Termin über die Gast-Seite anmelden: eigene Fragen wie bei der letzten Anmeldung zur Veranstaltung,
    Abteilungsfelder aus dem aktuellen Abteilungsprofil (das Profil bleibt unverändert). Erst
    nach der Bestätigung; Termine außerhalb von ``further_occurrences`` und bei nicht mehr gültiger Seite 404. Geprüft
    wird nur der gewählte Termin."""
    if not page_open(profile):
        raise Http404
    if needs_confirmation(profile):
        raise registration.RegistrationError("Bitte bestätige zuerst deine Anmeldung.")
    try:
        pk = int(occurrence_id)
    except TypeError, ValueError:
        raise Http404 from None
    person = profile.person
    occurrence = _further_candidates(person).filter(pk=pk).first()
    if occurrence is None:
        raise Http404
    try:
        registration.check_guest_register(occurrence, person, check_active=False)
    except registration.RegistrationError:
        raise Http404 from None
    last = (
        Participation.objects.filter(person=person, occurrence__event_id=occurrence.event_id)
        .order_by("-registered_at", "-pk")
        .first()
    )
    # Eigene Fragen aus der letzten Anmeldung, Abteilungsfelder aus dem aktuellen Abteilungsprofil: Alte Angaben
    # überschreiben nichts, was der Gast inzwischen geändert hat.
    answers = {key: value for key, value in (last.answers if last else {}).items() if key.startswith("q")}
    stored = (
        DepartmentProfile.objects.filter(person=person, department_id=occurrence.event.department_id or 0)
        .values_list("values", flat=True)
        .first()
    )
    for definition in registration.registration_fields(occurrence.event):
        value = (stored or {}).get(definition.key)
        if value is not None:
            answers[f"f{definition.pk}"] = value
    row = registration.register_guest(occurrence, person, answers=answers, note="", cleaned=True)
    row = Participation.objects.select_related("occurrence__event__department").get(pk=row.pk)
    transaction.on_commit(lambda: guest_mail.registered(person, [row]))
    return row


def own_fields(profile: GuestProfile) -> list[FieldDefinition]:
    """Selbst änderbare, aktive Felder der Abteilungen, bei denen die Person Gast ist (für „Meine Daten ändern“)."""
    departments = RoleAssignment.objects.filter(
        person_id=profile.person_id, kind=RoleKind.GUEST, department__isnull=False, department__is_active=True
    ).values("department_id")
    return list(
        FieldDefinition.objects.filter(department_id__in=departments, is_active=True, self_editable=True)
        .select_related("department")
        .prefetch_related("options")
        .order_by("department__position", "position", "pk")
    )


def can_edit_own(profile: GuestProfile) -> bool:
    """Eigene Daten über die Gast-Seite ändern: nur, solange sie als Gastdaten gepflegt werden (``page_open``)."""
    return page_open(profile)


def update_own(profile: GuestProfile, data: dict[str, Any]) -> Person:
    """Der Gast ändert seine Daten über die Gast-Seite (Schlüssel statt Benutzer): Rumpf- und Kontaktdaten, Gastdaten
    und selbst änderbare Felder (``f<ID>``). Nur eigene Daten, protokolliert mit Bezug auf die Person, ohne
    Handelnden. Ohne Recht (``can_edit_own``) ``PermissionDenied``."""
    if not can_edit_own(profile):
        raise PermissionDenied
    person = Person.objects.get(pk=profile.person_id)
    person_values = _clean_person(data)
    _require_name({**_current(person), **person_values}, own=True)
    if "email" in person_values and not person_values["email"]:
        raise ValidationError(EMAIL_MISSING)
    profile_values = _clean_profile(data)
    fields = own_fields(profile)
    with transaction.atomic():
        if person_values:
            people_services.update_person(person, person_values, None, fields=tuple(person_values), how="Gast-Seite")
        locked = GuestProfile.objects.select_for_update().get(pk=profile.pk)
        names = list(profile_values)
        before = audit.snapshot(locked, names)
        for name, value in profile_values.items():
            setattr(locked, name, value)
        changes = audit.diff(before, audit.snapshot(locked, names), _labels())
        if changes:
            locked.save(update_fields=names)
            audit.log(
                Area.EVENTS,
                "guest_update",
                f"Gastdaten von „{person}“ geändert (Gast-Seite)",
                actor=None,
                person_id=person.pk,
                changes=changes,
            )
        by_department: dict[int, dict[str, Any]] = {}
        for definition in fields:
            key = f"f{definition.pk}"
            if key in data:
                by_department.setdefault(definition.department_id, {})[definition.key] = data[key]
        for department_id, values in by_department.items():
            department_profile, _created = DepartmentProfile.objects.get_or_create(
                person=person, department_id=department_id
            )
            people_fields.set_values(department_profile, values, None, self_service=True, how="Gast-Seite")
    return person


# Aufräumen (alle 5 Minuten)


def cleanup_unconfirmed(now: Any = None) -> int:
    """Unbestätigte Gäste vom Anmeldelink nach 24 Stunden löschen (Ruling R7): Gastdaten über den Anmeldelink
    (``via_link``), ohne Bestätigung, älter als 24 Stunden und ohne anderen Bezug (``editable_ids``) – unabhängig
    davon, ob die Teilnahmen inzwischen abgesagt oder weggefallen sind. Von Übungsleitern oder der Leitung
    eingetragene Gäste nie. Person, Gastdaten, Teilnahmen und Rolle gehen mit, das Änderungsprotokoll über die Person
    auch; übrig bleibt nur ein Eintrag ohne Namen über das Löschen (Ruling R11, wie bei ``cleanup``). Dazu das
    Protokoll der Anmeldungen je IP-Adresse nach einem Tag und übrige unbestätigte Teilnahmen nach 24 Stunden (Ruling
    R20). Liefert die Zahl der gelöschten Personen."""
    now = now or timezone.now()
    GuestSignupLog.objects.filter(created_at__lt=now - SIGNUP_LOG_KEEP).delete()
    candidates = GuestProfile.objects.filter(
        via_link=True, confirmed_at__isnull=True, created_at__lt=now - PENDING_KEEP
    ).values_list("person_id", flat=True)
    removable = editable_ids(list(candidates))
    count = 0
    for person_id in sorted(removable):
        with transaction.atomic():
            # In der Transaktion erneut prüfen: Der Gast könnte inzwischen bestätigt haben oder anders gebunden sein.
            still = GuestProfile.objects.filter(
                person_id=person_id, via_link=True, confirmed_at__isnull=True, created_at__lt=now - PENDING_KEEP
            ).exists()
            if not still or person_id not in editable_ids([person_id]):
                continue
            Person.objects.filter(pk=person_id).delete()
            audit.forget_person(person_id)
            audit.log(
                Area.EVENTS,
                "guest_unconfirmed_delete",
                "Unbestätigter Gast gelöscht (automatisch nach 24 Stunden)",
                actor=None,
                person_id=person_id,
            )
        count += 1
    _drop_stale_pending(now)
    return count


def _drop_stale_pending(now: Any) -> None:
    """Unbestätigte Teilnahmen älter als 24 Stunden löschen, auch bei Personen, die bleiben (z. B. inzwischen Mitglied
    oder Benutzer; Ruling R20). Je Person ein Eintrag ohne Namen."""
    stale = Participation.objects.filter(status=ParticipationStatus.PENDING, registered_at__lt=now - PENDING_KEEP)
    for person_id in sorted(set(stale.values_list("person_id", flat=True))):
        with transaction.atomic():
            removed = stale.filter(person_id=person_id).delete()[1].get(Participation._meta.label, 0)
            if removed:
                audit.log(
                    Area.EVENTS,
                    "participation_pending_delete",
                    f"{removed} unbestätigte Anmeldung(en) gelöscht (automatisch nach 24 Stunden)",
                    actor=None,
                    person_id=person_id,
                )


def cleanup_unconfirmed_job() -> None:
    """Job für den Zeitplaner (alle 5 Minuten)."""
    cleanup_unconfirmed()


# Löschen nach 90 Tagen (nächtlich)

GUEST_KEEP_DAYS = 90
CLEANUP_HOW = "automatisch 90 Tage nach dem letzten Termin"


# Weitere Bezüge, die andere Apps anmelden (Etappe 3: Abrechnungen, Stundensätze); ``events`` kennt sie nicht. Liefert
# ein QuerySet mit ``person_id``-Werten; diese Personen gelten als gebunden.
Binding = Callable[[], QuerySet[Any]]
_bindings: list[Binding] = []


def register_binding(func: Binding) -> None:
    """Bezug anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if func not in _bindings:
        _bindings.append(func)


def _bound_ids(person_ids: Iterable[int]) -> set[int]:
    """IDs der Personen mit einem Bezug außer der Rolle Gast: Benutzer, Vereins- oder Abteilungsmitgliedschaft (auch
    beendete), andere Rolle, Vertretung (in beide Richtungen), offene Einladung oder fest eingeteilt in einem
    Zeitplan, dazu angemeldete Bezüge (``register_binding``). Sie werden nie automatisch gelöscht. Eine Abfrage.

    Weiter gefasst als ``editable_ids``: Dort geht es darum, wer Gastdaten pflegt (vertretene Personen und feste
    Übungsleiter dürfen weiter als Gast gepflegt werden), hier darum, dass das Löschen keine Verknüpfungen anderer
    (Vertretung, Zeitplan) mitreißt."""
    from .models import ScheduleTrainer

    ids = list(person_ids)
    registered = Q()
    for func in list(_bindings):
        registered |= Q(pk__in=func())
    return set(
        Person.objects.filter(pk__in=ids)
        .filter(
            Q(user__isnull=False)
            | Q(pk__in=ClubMembership.objects.values("person_id"))
            | Q(pk__in=DepartmentMembership.objects.values("person_id"))
            | Q(pk__in=RoleAssignment.objects.exclude(kind=RoleKind.GUEST).values("person_id"))
            | Q(pk__in=Representation.objects.values("representative_id"))
            | Q(pk__in=Representation.objects.values("represented_id"))
            | Q(pk__in=Invitation.objects.filter(accepted_at__isnull=True).values("person_id"))
            | Q(pk__in=ScheduleTrainer.objects.values("person_id"))
            | registered
        )
        .values_list("pk", flat=True)
    )


def _expired_roles(day: date, person_ids: Iterable[int] | None = None) -> dict[int, list[RoleAssignment]]:
    """Abgelaufene Rollen Gast je Person: Der letzte Termin der Person (Teilnahme mit jedem Status außer unbestätigt,
    bei jedem Veranstalter) bzw. das Anlegen der Rolle, je nachdem, was später liegt, ist mehr als
    ``GUEST_KEEP_DAYS`` Tage vor ``day`` (Ortszeit). Mit ``person_ids`` nur für diese Personen."""
    last_start = (
        Participation.objects.filter(person_id=OuterRef("person_id"))
        .exclude(status=ParticipationStatus.PENDING)
        .order_by("-occurrence__starts_at")
        .values("occurrence__starts_at")[:1]
    )
    limit = day - timedelta(days=GUEST_KEEP_DAYS)
    expired: dict[int, list[RoleAssignment]] = {}
    roles = RoleAssignment.objects.filter(kind=RoleKind.GUEST).annotate(last_start=Subquery(last_start))
    if person_ids is not None:
        roles = roles.filter(person_id__in=list(person_ids))
    for role in roles.select_related("person", "department").order_by("person_id", "pk"):
        reference = timezone.localdate(role.created_at)
        if role.last_start is not None:
            reference = max(reference, timezone.localdate(role.last_start))
        if reference < limit:
            expired.setdefault(role.person_id, []).append(role)
    return expired


def cleanup(today: date | None = None) -> int:
    """Täglicher Job (Spec 6.11): Die Rolle Gast endet 90 Tage nach dem letzten Termin der Person (``_expired_roles``).
    Hat die Person danach keine Rolle Gast mehr und keinen anderen Bezug (``_bound_ids``), wird sie gelöscht – mit
    Teilnahmen, Gastdaten, Favoriten, Abteilungsprofilen und den Einträgen im Änderungsprotokoll; übrig bleibt nur ein
    Eintrag ohne Namen über das Löschen. Sonst wird nur die Rolle entzogen und, ohne weitere Rolle Gast, die Gastdaten
    gelöscht, ebenso das Abteilungsprofil beim Veranstalter, wenn die Person dort sonst keinen Bezug hat (alles
    protokolliert). Eine Transaktion je Person, in der die abgelaufenen Rollen neu bestimmt werden (eine inzwischen
    eingetragene Teilnahme verhindert das Löschen); idempotent. Liefert die Zahl der gelöschten Personen."""
    day = today or timezone.localdate()
    count = 0
    for person_id in list(_expired_roles(day)):
        with transaction.atomic():
            roles = _expired_roles(day, [person_id]).get(person_id)
            if not roles:
                continue
            remaining = RoleAssignment.objects.filter(person_id=person_id, kind=RoleKind.GUEST).exclude(
                pk__in=[role.pk for role in roles]
            )
            if not remaining.exists() and person_id not in _bound_ids([person_id]):
                audit.forget_person(person_id)
                Person.objects.filter(pk=person_id).delete()
                audit.log(
                    Area.EVENTS,
                    "guest_delete",
                    f"Gast gelöscht ({CLEANUP_HOW})",
                    actor=None,
                    person_id=person_id,
                )
                count += 1
                continue
            person = roles[0].person
            for role in roles:
                people_services.remove_role(role, None, how=CLEANUP_HOW)
                if role.department is not None:
                    _drop_department_profile(person, role.department)
            if not remaining.exists() and GuestProfile.objects.filter(person_id=person_id).delete()[0]:
                audit.log(
                    Area.EVENTS,
                    "guest_data_delete",
                    f"Gastdaten von {person} gelöscht ({CLEANUP_HOW})",
                    actor=None,
                    person_id=person_id,
                )
    return count


def _drop_department_profile(person: Person, department: Department) -> None:
    """Abteilungsprofil beim Veranstalter einer abgelaufenen Rolle Gast löschen, wenn die Person zu der Abteilung
    sonst keinen Bezug hat (keine Mitgliedschaft dort, auch keine beendete, keine Rolle dort); protokolliert."""
    if (
        DepartmentMembership.objects.filter(person=person, department=department).exists()
        or RoleAssignment.objects.filter(person=person, department=department).exists()
    ):
        return
    if DepartmentProfile.objects.filter(person=person, department=department).delete()[0]:
        audit.log(
            Area.EVENTS,
            "guest_fields_delete",
            f"Angaben von {person} für {department} gelöscht ({CLEANUP_HOW})",
            actor=None,
            person_id=person.pk,
        )


def cleanup_job() -> None:
    """Job für den Zeitplaner (nachts)."""
    cleanup()
