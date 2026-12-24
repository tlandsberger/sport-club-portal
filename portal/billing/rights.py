"""Rechte der Abrechnung, aufbauend auf ``portal/people/rights.py``. ``department=None`` steht für den Verein als
Veranstalter. Administratoren pflegen nie Sätze (Spec 5.1)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.db.models import Q

from portal.club.models import Department
from portal.people import rights
from portal.people.models import Person, Representation, RoleAssignment, RoleKind

from .models import LOCKING_STATUSES, Claim, ClaimStatus


def can_manage_rates(user: Any, department: Department | None) -> bool:
    """Stundensätze des Veranstalters pflegen: Abteilungsleiter der (aktiven) Abteilung und Vereinsleiter; beim Verein
    nur Vereinsleiter."""
    if rights.is_club_head(user):
        return True
    return department is not None and rights.led_departments(user).filter(pk=department.pk).exists()


def _self_approving_head(person: Person, department: Department) -> bool:
    return RoleAssignment.objects.filter(
        person=person, kind=RoleKind.DEPARTMENT_HEAD, department=department, allows_self_approval=True
    ).exists()


def can_edit_rate(user: Any, department: Department | None, person: Person) -> bool:
    """Satz von ``person`` beim Veranstalter anlegen oder löschen. Den eigenen Satz und den einer vertretenen Person
    nur mit „Darf eigene Abrechnungen freigeben“ an der eigenen Rolle Abteilungsleiter dieser Abteilung; beim Verein
    nie (wie ``people.rights.can_approve``)."""
    if not can_manage_rates(user, department):
        return False
    if not rights.is_self_approval(user, person):
        return True
    own = rights.person_of(user)
    return department is not None and own is not None and _self_approving_head(own, department)


def is_own_rate(user: Any, person: Person) -> bool:
    """Eigener Satz (eigene oder vertretene Person): Vermerk „eigener Satz“ im Protokoll."""
    return rights.is_self_approval(user, person)


def rate_editor_map(department: Department | None, persons: list[Person]) -> dict[int, bool]:
    """Gibt es je Person jemanden mit aktivem Benutzer, der ihren Satz pflegen darf? Für den Hinweis auf der Seite
    „Stundensätze“; feste Zahl Abfragen."""
    leaders = RoleAssignment.objects.filter(kind=RoleKind.CLUB_HEAD, person__user__is_active=True)
    if department is not None and department.is_active:
        heads = RoleAssignment.objects.filter(
            kind=RoleKind.DEPARTMENT_HEAD, department=department, person__user__is_active=True
        )
        if heads.filter(allows_self_approval=True).exists():
            return {person.pk: True for person in persons}
        leaders = leaders | heads
    leader_ids = set(leaders.values_list("person_id", flat=True))
    ids = [person.pk for person in persons]
    own_side: dict[int, set[int]] = {pk: {pk} for pk in ids}
    for represented, representative in Representation.objects.filter(represented_id__in=ids).values_list(
        "represented_id", "representative_id"
    ):
        own_side[represented].add(representative)
    return {pk: bool(leader_ids - own_side[pk]) for pk in ids}


def rate_editors_exist(department: Department | None, person: Person) -> bool:
    """``rate_editor_map`` für eine Person."""
    return rate_editor_map(department, [person])[person.pk]


def rate_editor_check(user: Any, department: Department | None) -> Callable[[Person], bool]:
    """``can_edit_rate`` für viele Personen: Rechte und eigene Seite einmal geladen, danach ohne Abfrage je Person."""
    if not can_manage_rates(user, department):
        return lambda person: False
    own = rights.person_of(user)
    if own is None:
        return lambda person: False
    own_side = {own.pk, *Representation.objects.filter(representative=own).values_list("represented_id", flat=True)}
    self_ok = department is not None and _self_approving_head(own, department)
    return lambda person: person.pk not in own_side or self_ok


def rate_organizers(user: Any) -> list[Department | None]:
    """Veranstalter, deren Sätze der Benutzer pflegt: zuerst der Verein (``None``), dann die Abteilungen."""
    club: list[Department | None] = [None] if rights.is_club_head(user) else []
    return club + list(rights.led_departments(user))


def manages_any_rates(user: Any) -> bool:
    """Pflegt der Benutzer irgendwo Sätze (Menüpunkt „Stundensätze“)? Wie ``rate_organizers``, in einer Abfrage."""
    own = rights.person_of(user)
    if own is None:
        return False
    leader = Q(kind=RoleKind.CLUB_HEAD) | Q(kind=RoleKind.DEPARTMENT_HEAD, department__is_active=True)
    return RoleAssignment.objects.filter(leader, person=own).exists()


# Abrechnungen


def can_submit(user: Any, person: Person) -> bool:
    """Einreichen: die Person selbst oder ihr Vertreter (wie Stunden bestätigen)."""
    own = rights.person_of(user)
    if own is None:
        return False
    return own.pk == person.pk or Representation.objects.filter(representative=own, represented=person).exists()


def can_review(user: Any, department: Department | None) -> bool:
    """Leiter des Veranstalters bzw. Vereinsleiter (sehen Abrechnungen des Veranstalters; Administratoren nie)."""
    if rights.person_of(user) is None:
        return False
    if rights.is_club_head(user):
        return True
    return department is not None and rights.led_departments(user).filter(pk=department.pk).exists()


def reviews_any(user: Any) -> bool:
    """Prüft der Benutzer irgendwo Abrechnungen (Menüpunkt „Abrechnungen“)? Leiter wie bei den Sätzen."""
    return manages_any_rates(user)


def review_organizers(user: Any) -> list[Department | None]:
    """Veranstalter, deren Abrechnungen der Benutzer prüft: zuerst der Verein (``None``), dann die aktiven
    Abteilungen; Vereinsleiter zusätzlich deaktivierte Abteilungen mit Abrechnungen (aus der Zeit davor)."""
    found = rate_organizers(user)
    if rights.is_club_head(user):
        found += list(Department.objects.filter(is_active=False, claims__isnull=False).distinct())
    return found


def _own_side(own: Person) -> set[int]:
    """Eigene und vertretene Personen (``people.rights.is_self_approval`` für viele Personen)."""
    return {own.pk, *Representation.objects.filter(representative=own).values_list("represented_id", flat=True)}


def can_view_claim(user: Any, claim: Claim) -> bool:
    """Abrechnung sehen: die Person, ihre Vertreter und alle, die sie freigeben dürfen (unabhängig vom Status)."""
    return can_submit(user, claim.person) or rights.can_approve(user, claim.department, claim.person)


def can_decide(user: Any, claim: Claim) -> bool:
    """Freigeben oder zurückgeben: Die Abrechnung ist eingereicht (Freigeben, Zurückgeben) oder freigegeben (Korrektur
    durch Zurückgeben), und ``people.rights.can_approve`` gilt für den Veranstalter und die Person."""
    return claim.status in LOCKING_STATUSES and rights.can_approve(user, claim.department, claim.person)


def decide_check(user: Any, department: Department | None) -> Callable[[Claim], bool]:
    """``can_decide`` für viele Abrechnungen eines Veranstalters: Rechte einmal geladen, danach ohne Abfrage je
    Abrechnung (Prüfansicht)."""
    own = rights.person_of(user)
    if own is None:
        return lambda claim: False
    leader = rights.is_club_head(user) or (
        department is not None and rights.led_departments(user).filter(pk=department.pk).exists()
    )
    if not leader:
        return lambda claim: False
    own_side = _own_side(own)
    self_ok = department is not None and _self_approving_head(own, department)
    return lambda claim: claim.status in LOCKING_STATUSES and (claim.person_id not in own_side or self_ok)


def decidable_counts(user: Any, offices: rights.Offices | None = None) -> dict[int | None, int]:
    """Je Veranstalter (``None`` für den Verein) die Zahl der eingereichten Abrechnungen, die der Benutzer freigeben
    darf (wie ``decide_check``: Vereinsleiter alle, Abteilungsleiter ihre aktiven Abteilungen, eigene und vertretene
    Personen nur mit „Darf eigene Abrechnungen freigeben“). Für „Zu tun“; ``offices``: die schon geladenen Ämter.
    Höchstens drei Abfragen."""
    own = rights.person_of(user)
    if own is None:
        return {}
    offices = offices if offices is not None else rights.offices(user)
    if not offices.club_head and not offices.heads:
        return {}
    claims = Claim.objects.filter(status=ClaimStatus.SUBMITTED)
    if not offices.club_head:
        claims = claims.filter(department_id__in=offices.heads)
    rows = list(claims.values_list("department_id", "person_id"))
    if not rows:
        return {}
    own_side = _own_side(own)
    self_ok = set(
        RoleAssignment.objects.filter(person=own, kind=RoleKind.DEPARTMENT_HEAD, allows_self_approval=True).values_list(
            "department_id", flat=True
        )
    )
    found: dict[int | None, int] = {}
    for department_id, person_id in rows:
        if person_id not in own_side or (department_id is not None and department_id in self_ok):
            found[department_id] = found.get(department_id, 0) + 1
    return found


def decider_persons(claims: list[Claim]) -> dict[int, set[int]]:
    """Je Abrechnung die Personen mit aktivem Benutzer, die sie freigeben dürfen (wie ``people.rights.can_approve``):
    Vereinsleiter und Abteilungsleiter der aktiven Abteilung; die eigene oder vertretene Person nur mit „Darf eigene
    Abrechnungen freigeben“ an der Rolle Abteilungsleiter dieser Abteilung. Feste Zahl Abfragen."""
    active = Q(person__user__is_active=True)
    club_heads = set(RoleAssignment.objects.filter(active, kind=RoleKind.CLUB_HEAD).values_list("person_id", flat=True))
    department_ids = {claim.department_id for claim in claims if claim.department_id is not None}
    heads: dict[int, set[int]] = {}
    self_ok: dict[int, set[int]] = {}
    roles = RoleAssignment.objects.filter(active, kind=RoleKind.DEPARTMENT_HEAD, department_id__in=department_ids)
    for person_id, department_id, allowed, is_active in roles.values_list(
        "person_id", "department_id", "allows_self_approval", "department__is_active"
    ):
        if is_active:
            heads.setdefault(department_id, set()).add(person_id)
        if allowed:
            self_ok.setdefault(department_id, set()).add(person_id)
    representatives: dict[int, set[int]] = {}
    for represented, representative in Representation.objects.filter(
        represented_id__in={claim.person_id for claim in claims}
    ).values_list("represented_id", "representative_id"):
        representatives.setdefault(represented, set()).add(representative)
    result = {}
    for claim in claims:
        leaders = club_heads | heads.get(claim.department_id or 0, set())
        own_side = {claim.person_id, *representatives.get(claim.person_id, set())}
        self_approvers = self_ok.get(claim.department_id or 0, set())
        result[claim.pk] = {person for person in leaders if person not in own_side or person in self_approvers}
    return result


def deciders(claim: Claim) -> list[Any]:
    """Aktive Benutzer, die die Abrechnung freigeben dürfen (für Benachrichtigungen und den Hinweis „niemand kann
    freigeben“)."""
    from portal.accounts.models import User

    persons = decider_persons([claim])[claim.pk]
    return list(User.objects.filter(person__pk__in=persons, is_active=True).order_by("pk"))
