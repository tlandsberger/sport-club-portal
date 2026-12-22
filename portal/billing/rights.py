"""Rechte der Abrechnung, aufbauend auf ``portal/people/rights.py``. ``department=None`` steht für den Verein als
Veranstalter. Administratoren pflegen nie Sätze (Spec 5.1)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.db.models import Q

from portal.club.models import Department
from portal.people import rights
from portal.people.models import Person, Representation, RoleAssignment, RoleKind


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
