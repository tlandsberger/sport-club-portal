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
- **Personen der Abteilung** umfassen Gäste mit Teilnahme an ihren Veranstaltungen (``department_guests``, angemeldet
  bei ``rights.register_department_persons``).

Anlegen und Ändern werden mit Bezug auf die Person protokolliert. Nach dem Eintragen meldet der Haken
``guest_added`` (``participation``, ``by``) das Ereignis, z. B. für die Mail an den Gast.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, QuerySet
from django.utils import timezone

from portal.accounts.models import Invitation
from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.people import rights
from portal.people import services as people_services
from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)

from . import hooks, registration
from .models import GuestProfile, Occurrence, Participation, ParticipationStatus
from .participants import can_lead

PERSON_FIELDS = ("first_name", "last_name", "birth_date", "gender", "email", "phone")
PROFILE_FIELDS = ("home_club", "emergency_contact", "guardians")
NOT_WELCOME = "Bei dieser Veranstaltung sind keine Gäste vorgesehen."
CONSENT_MISSING = "Bitte bestätige, dass der Gast mit dem Datenschutzhinweis einverstanden ist."


def is_guest(person: Person) -> bool:
    """Hat die Person die Rolle Gast (bei irgendeinem Veranstalter)?"""
    return RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST).exists()


def editable_ids(person_ids: Iterable[int]) -> set[int]:
    """IDs der Personen, deren Daten als Gastdaten gepflegt werden: mit Gastdaten und ohne jeden anderen Bezug – keine
    Vereins- oder Abteilungsmitgliedschaft, kein Benutzer, keine offene Einladung, keine andere Rolle als Gast und
    niemand, den die Person vertritt. Sonst pflegen Verein bzw. Person die Daten. Eine Abfrage."""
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
    """Gastdaten ändern: Leitung/Administration des Veranstalters einer Teilnahme des Gastes oder wer einen seiner
    Termine leitet (``can_lead``, für Übungsleiter also bis 14 Tage nach dem Termin)."""
    if rights.person_of(user) is None or person.pk not in editable_ids([person.pk]):
        return False
    occurrences = Occurrence.objects.filter(participations__person=person).select_related("event__department")
    return any(can_lead(user, occurrence) for occurrence in occurrences.distinct())


def _clean_person(data: dict[str, Any]) -> dict[str, Any]:
    values = {name: data[name] for name in PERSON_FIELDS if name in data}
    for name in ("first_name", "last_name", "email", "phone", "gender"):
        if name in values:
            values[name] = (values[name] or "").strip()
    return values


def _clean_profile(data: dict[str, Any]) -> dict[str, Any]:
    return {name: (data[name] or "").strip() for name in PROFILE_FIELDS if name in data}


def _require_name(values: dict[str, Any]) -> None:
    missing = [label for name, label in (("first_name", "Vorname"), ("last_name", "Nachname")) if not values.get(name)]
    if missing:
        raise ValidationError(f"Bitte gib {' und '.join(missing)} des Gastes an.")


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
    Ohne Recht (``can_edit_guest``) ``PermissionDenied``; Vor- und Nachname bleiben Pflicht."""
    if not can_edit_guest(by, person):
        raise PermissionDenied
    person_values = _clean_person(data)
    _require_name({"first_name": person.first_name, "last_name": person.last_name, **person_values})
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
