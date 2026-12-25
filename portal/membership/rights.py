"""Rechte der Mitgliedschaft, auf Basis von ``portal.people.rights``.

- **Ändern** (Anträge entscheiden, Austritte, Tarife, Kündigungsregeln, SEPA, Einstellungen): nur Vereinsleiter.
- **Sehen** (Seiten „Verein“ → „Mitgliedschaft“): Vereinsleiter und -administratoren; Administratoren entscheiden nie
  (ADR 0006).

- **Mitgliedsantrag unter „Ich“** wie Austritt erklären (``acts_for``); ein neues Kind beantragen nur Volljährige.
- **Austritt erklären:** die Person selbst und ihre Vertreter (bei Minderjährigen nur diese, ``is_minor``),
  Vereinsleiter für alle (``can_declare``).

Ansichten: außerhalb der Sicht 404, sichtbar ohne Recht 403.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Exists, Q

from portal.people import rights as people_rights
from portal.people import services as people_services
from portal.people.models import ClubMembership, Person, Representation, RoleAssignment, RoleKind

from . import config
from .models import MembershipRequest, MembershipSettings, RequestStatus


def is_head(user: Any) -> bool:
    return people_rights.is_club_head(user)


def has_other_head(user: Any) -> bool:
    """Gibt es neben dem Benutzer einen weiteren aktiven Vereinsleiter (mit Benutzer)?"""
    heads = RoleAssignment.objects.filter(kind=RoleKind.CLUB_HEAD, person__user__is_active=True)
    own = people_rights.person_of(user)
    if own is not None:
        heads = heads.exclude(person=own)
    return heads.exists()


def can_view_requests(user: Any) -> bool:
    """Seiten der Mitgliedschaft im Verein sehen: Vereinsleiter oder -administrator."""
    return people_rights.is_club_manager(user)


def is_minor(person: Person) -> bool:
    """Minderjährig für die Mitgliedschaft (Antrag, Austritt, Bankverbindung): bekanntes Geburtsdatum und noch nicht
    18. Ohne Geburtsdatum handelt die Person selbst."""
    return person.birth_date is not None and not people_services.is_adult(person)


def acts_for(user: Any, person: Person) -> bool:
    """Für die Person handeln (Austritt erklären, später Antrag und Bankverbindung): die Person selbst, wenn sie
    nicht minderjährig ist (``is_minor``), und ihre Vertreter."""
    own = people_rights.person_of(user)
    if own is None:
        return False
    if own.pk == person.pk:
        return not is_minor(person)
    return Representation.objects.filter(representative=own, represented=person).exists()


def can_declare(user: Any, person: Person) -> bool:
    """Austritt erklären: wer für die Person handelt; Vereinsleiter für alle."""
    return acts_for(user, person) or is_head(user)


def family_query(own: Person) -> Q:
    """Bedingung „die eigene Person oder eine vertretene“ (Spalte ``person``)."""
    return Q(person=own) | Q(person__representatives__representative=own)


def has_membership_page(user: Any) -> bool:
    """Punkt „Mitgliedschaft“ in „Ich“: wenn die eigene oder eine vertretene Person Vereinsmitglied ist oder war, der
    Benutzer Mitgliedsanträge gestellt hat (bzw. es welche für die Familie gibt) oder das Portal Anträge annimmt
    (``config.accepting``: Schalter an und alle Voraussetzungen erfüllt; dann kann jeder Benutzer einen stellen).
    Eine Abfrage; nur bei eingeschaltetem Schalter ohne andere Gründe die Prüfung der Voraussetzungen dazu."""
    own = people_rights.person_of(user)
    if own is None:
        return False
    requests = MembershipRequest.objects.exclude(status=RequestStatus.DRAFT).filter(
        Q(submitted_by=user) | family_query(own)
    )
    found = (
        Person.objects.filter(pk=own.pk)
        .annotate(
            member=Exists(ClubMembership.objects.filter(family_query(own))),
            requested=Exists(requests),
            accepting=Exists(MembershipSettings.objects.filter(pk=1, accepting=True)),
        )
        .values_list("member", "requested", "accepting")
        .first()
    )
    if found is None:
        return False
    member, requested, switched_on = found
    return bool(member or requested or (switched_on and config.accepting()))


def can_see_full_iban(user: Any, person: Person) -> bool:
    """Volle IBAN in der Auskunft der Person: wer für sie handelt (``acts_for``: die Person selbst, wenn sie nicht
    minderjährig ist, und ihre Vertreter) und Vereinsleiter; sonst (auch Vereinsadministratoren und Minderjährige
    selbst) nur maskiert."""
    return acts_for(user, person) or is_head(user)
