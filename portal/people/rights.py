"""Zentrales Rechte-Modul. Jede Prüfung beantwortet die Frage mit Bezug: Verein oder Abteilung X.

Inaktive oder anonyme Benutzer haben keine Rechte. Vereinsrollen umfassen die Abteilungsrollen: Ein Vereinsleiter
leitet jede aktive Abteilung, ein Vereinsadministrator administriert jede aktive Abteilung. Administratoren erteilen
keine Freigaben.

Ansichten nutzen das so: Objekt außerhalb von ``visible_persons`` → 404, sichtbar ohne Änderungsrecht → 403.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db.models import Q, QuerySet
from django.utils import timezone

from portal.club.models import Department

from .models import DepartmentMembership, Person, Representation, RoleAssignment, RoleKind

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser

    from portal.accounts.models import User

    AnyUser = User | AnonymousUser
else:
    AnyUser = Any


# Benutzer und Vereinsrollen


def person_of(user: AnyUser) -> Person | None:
    """Person des angemeldeten, aktiven Benutzers, sonst ``None``."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return None
    person: Person | None = getattr(user, "person", None)
    return person


def holds_role(person: Person, *kinds: RoleKind | str) -> bool:
    """Hat die Person eine der Rollen (egal in welcher Abteilung)? Unabhängig davon, ob ihr Benutzer aktiv oder
    eingerichtet ist – für Prüfungen an der Zielperson."""
    return RoleAssignment.objects.filter(person=person, kind__in=[str(kind) for kind in kinds]).exists()


def _has_role(person: Person | None, kind: RoleKind) -> bool:
    return person is not None and holds_role(person, kind)


def is_club_head(user: AnyUser) -> bool:
    return _has_role(person_of(user), RoleKind.CLUB_HEAD)


def is_club_admin(user: AnyUser) -> bool:
    return _has_role(person_of(user), RoleKind.CLUB_ADMIN)


def is_club_manager(user: AnyUser) -> bool:
    """Leiter oder Administrator des Vereins."""
    person = person_of(user)
    if person is None:
        return False
    return RoleAssignment.objects.filter(person=person, kind__in=[RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN]).exists()


# Abteilungen


def _departments_with_role(user: AnyUser, club_kind: RoleKind, department_kind: RoleKind) -> QuerySet[Department]:
    person = person_of(user)
    if person is None:
        return Department.objects.none()
    active = Department.objects.filter(is_active=True)
    if _has_role(person, club_kind):
        return active
    return active.filter(roles__person=person, roles__kind=department_kind).distinct()


def led_departments(user: AnyUser) -> QuerySet[Department]:
    """Vereinsleiter: alle aktiven Abteilungen; sonst die eigenen Abteilungsleitungen."""
    return _departments_with_role(user, RoleKind.CLUB_HEAD, RoleKind.DEPARTMENT_HEAD)


def administered_departments(user: AnyUser) -> QuerySet[Department]:
    """Vereinsadministrator: alle aktiven Abteilungen; sonst die eigenen Abteilungsadministrationen."""
    return _departments_with_role(user, RoleKind.CLUB_ADMIN, RoleKind.DEPARTMENT_ADMIN)


def managed_departments(user: AnyUser) -> QuerySet[Department]:
    """Abteilungen, die der Benutzer leitet oder administriert."""
    person = person_of(user)
    if person is None:
        return Department.objects.none()
    active = Department.objects.filter(is_active=True)
    if is_club_manager(user):
        return active
    kinds = [RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN]
    return active.filter(roles__person=person, roles__kind__in=kinds).distinct()


@dataclass(frozen=True)
class Offices:
    """Ämter eines Benutzers, in einer Abfrage geladen: Vereinsleiter/-administrator und die eigenen Abteilungsleitungen
    und -administrationen in aktiven Abteilungen. Die Prüfungen folgen denselben Regeln wie ``led_departments``,
    ``administered_departments`` und ``managed_departments`` (``department=None`` steht für den Verein); für viele
    Prüfungen derselben Anfrage, z. B. im Menü."""

    club_head: bool = False
    club_admin: bool = False
    heads: frozenset[int] = frozenset()
    admins: frozenset[int] = frozenset()
    departments: tuple[Department, ...] = ()  # mit eigenem Amt, in der Sortierung des Vereins

    @property
    def club_manager(self) -> bool:
        return self.club_head or self.club_admin

    def leads(self, department: Department | None) -> bool:
        """Leiter des Veranstalters (wie ``can_approve`` ohne eigene Sachen); Administratoren nie."""
        if department is None or self.club_head:
            return self.club_head
        return department.pk in self.heads

    def administers(self, department: Department | None) -> bool:
        if department is None:
            return self.club_admin
        return department.is_active and (self.club_admin or department.pk in self.admins)

    def manages(self, department: Department | None) -> bool:
        if department is None:
            return self.club_manager
        return department.is_active and (self.club_manager or department.pk in self.heads | self.admins)


def offices(user: AnyUser) -> Offices:
    """``Offices`` des Benutzers; ohne Person keine Ämter."""
    person = person_of(user)
    if person is None:
        return Offices()
    department_kinds = [RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN]
    club_kinds = [RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN]
    roles = list(
        RoleAssignment.objects.filter(
            Q(kind__in=department_kinds, department__is_active=True) | Q(kind__in=club_kinds), person=person
        ).select_related("department")
    )
    departments = {role.department.pk: role.department for role in roles if role.department is not None}
    ids = [(role.kind, role.department.pk) for role in roles if role.department is not None]
    return Offices(
        club_head=any(role.kind == RoleKind.CLUB_HEAD for role in roles),
        club_admin=any(role.kind == RoleKind.CLUB_ADMIN for role in roles),
        heads=frozenset(pk for kind, pk in ids if kind == RoleKind.DEPARTMENT_HEAD),
        admins=frozenset(pk for kind, pk in ids if kind == RoleKind.DEPARTMENT_ADMIN),
        departments=tuple(sorted(departments.values(), key=lambda item: (item.position, item.name))),
    )


# Weitere Personen der Abteilung, die andere Apps beisteuern (z. B. Gäste ihrer Veranstaltungen); ``people`` kennt
# diese Apps nicht.
DepartmentPersons = Callable[[Department], "QuerySet[Person] | Iterable[int]"]
_department_person_providers: list[DepartmentPersons] = []


def register_department_persons(provider: DepartmentPersons) -> None:
    """Weitere Personen der Abteilung anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    if provider not in _department_person_providers:
        _department_person_providers.append(provider)


def _provided(departments: Any) -> list[Q]:
    if not _department_person_providers:
        return []
    items = list(departments) if isinstance(departments, QuerySet) else [departments]
    found: list[Q] = []
    for provider in _department_person_providers:
        for department in items:
            persons = provider(department)
            found.append(Q(pk__in=persons.values("pk") if isinstance(persons, QuerySet) else list(persons)))
    return found


def _persons_of(departments: Any, *, provided: bool = True) -> QuerySet[Person]:
    """Personen der Abteilungen (eine Abteilung oder ein Queryset): aktive Abteilungsmitglieder (heute),
    Rolleninhaber der Abteilung, die Vertreter der aktiven Mitglieder und – mit ``provided`` – was andere Apps anmelden
    (``register_department_persons``, z. B. Gäste). Vereinsrollen zählen nicht, die Rolle Gast nur über die
    angemeldeten Mengen. Die angemeldeten Mengen zählen nur für die Sicht, nicht für Rechte an der Person (Einladen,
    Rollen, Vertreter): dort ``provided=False`` (Ruling R3)."""
    today = timezone.localdate()
    lookup = "department__in" if isinstance(departments, QuerySet) else "department"
    members = (
        DepartmentMembership.objects.filter(**{lookup: departments}, joined_on__lte=today)
        .filter(Q(left_on__isnull=True) | Q(left_on__gte=today))
        .values("person_id")
    )
    role_holders = RoleAssignment.objects.filter(**{lookup: departments}).exclude(kind=RoleKind.GUEST)
    representatives = Representation.objects.filter(represented_id__in=members).values("representative_id")
    wanted = Q(pk__in=members) | Q(pk__in=role_holders.values("person_id")) | Q(pk__in=representatives)
    for extra in _provided(departments) if provided else []:
        wanted |= extra
    return Person.objects.filter(wanted).distinct()


def department_persons(department: Department) -> QuerySet[Person]:
    """Personen der Abteilung für die Sicht, mit Gästen ihrer Veranstaltungen."""
    return _persons_of(department)


def _managed_persons(user: AnyUser, *, provided: bool = True) -> QuerySet[Person]:
    """Personen der Abteilungen, die der Benutzer verwaltet; ``provided=False`` ohne die angemeldeten Mengen (für
    Rechte an der Person)."""
    return _persons_of(managed_departments(user), provided=provided)


def _in(persons: QuerySet[Person], person: Person) -> bool:
    return persons.filter(pk=person.pk).exists()


# Personen


def visible_persons(user: AnyUser) -> QuerySet[Person]:
    """Manager des Vereins: alle; sonst Personen der verwalteten Abteilungen, die eigene und vertretene Personen."""
    own = person_of(user)
    if own is None:
        return Person.objects.none()
    if is_club_manager(user):
        return Person.objects.all()
    represented = Representation.objects.filter(representative=own).values("represented_id")
    managed = _managed_persons(user).values("pk")
    return Person.objects.filter(Q(pk=own.pk) | Q(pk__in=represented) | Q(pk__in=managed)).distinct()


def can_view_person(user: AnyUser, person: Person) -> bool:
    return _in(visible_persons(user), person)


def can_edit_core_data(user: AnyUser, person: Person) -> bool:
    """Rumpfdaten ändert nur der Verein."""
    return is_club_manager(user)


def _represents(own: Person, person: Person) -> bool:
    return Representation.objects.filter(representative=own, represented=person).exists()


def can_edit_contact(user: AnyUser, person: Person) -> bool:
    """Kontaktdaten: Manager des Vereins, die Person selbst und ihre Vertreter."""
    own = person_of(user)
    if own is None:
        return False
    return own.pk == person.pk or is_club_manager(user) or _represents(own, person)


def can_manage_memberships(user: AnyUser) -> bool:
    """Vereins- und Abteilungsmitgliedschaften pflegt nur der Verein."""
    return is_club_manager(user)


def is_within_scope(user: AnyUser, person: Person) -> bool:
    """Gehört die Person ganz zu den verwalteten Abteilungen des Benutzers? Für Manager des Vereins immer. Sonst muss
    die Person zu einer verwalteten Abteilung gehören und darf keinen Bezug außerhalb haben: keine Rolle ohne
    Abteilung (Verein, Übungsleiter des Vereins), keine Rolle in einer anderen (auch inaktiven) Abteilung, keine
    Person einer anderen aktiven Abteilung und kein Vertreter einer Person außerhalb. Sonst könnte eine Abteilung
    über Einladung oder E-Mail-Änderung den Zugang einer Person mit Rechten anderswo übernehmen."""
    if person_of(user) is None:
        return False
    if is_club_manager(user):
        return True
    managed = managed_departments(user)
    # Nur über die Rolle Gast zur Abteilung gehörende Personen zählen nicht (Gäste haben kein Login, Ruling R3).
    inside = _managed_persons(user, provided=False)
    if not _in(inside, person):
        return False
    roles = RoleAssignment.objects.filter(person=person)
    if roles.filter(Q(department__isnull=True) | ~Q(department__in=managed)).exists():
        return False
    others = Department.objects.filter(is_active=True).exclude(pk__in=managed.values("pk"))
    if _in(_persons_of(others), person):
        return False
    return not Representation.objects.filter(representative=person).exclude(represented__in=inside).exists()


def can_invite(user: AnyUser, person: Person) -> bool:
    """Manager des Vereins; Abteilungen nur bei Personen, die ganz zu ihren verwalteten Abteilungen gehören
    (``is_within_scope``)."""
    return is_within_scope(user, person)


def can_manage_access(user: AnyUser, person: Person) -> bool:
    """Zugang und Einladungen einer Person verwalten. Zugänge von Vereinsleitern ändert nur der Verein, von
    Vereinsadministratoren nur ein Vereinsadministrator. Die Rollen der Zielperson gelten unabhängig davon, ob ihr
    Benutzer aktiv oder eingerichtet ist."""
    if not can_invite(user, person):
        return False
    if holds_role(person, RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN) and not is_club_manager(user):
        return False
    return not (holds_role(person, RoleKind.CLUB_ADMIN) and not is_club_admin(user))


DEPARTMENT_ASSIGNABLE = (RoleKind.TRAINER, RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN)


def _is_own(user: AnyUser, person: Person) -> bool:
    own = person_of(user)
    return own is not None and own.pk == person.pk


def assignable_roles(user: AnyUser, person: Person) -> list[tuple[RoleKind, Department | None]]:
    """Rollen, die der Benutzer der Person vergeben darf, je mit Bezug. Eigene Rollen ändert niemand selbst;
    Vereinsadministratoren ernennt nur ein Vereinsadministrator."""
    if person_of(user) is None or _is_own(user, person):
        return []
    if is_club_manager(user):
        departments = list(Department.objects.filter(is_active=True))
        club: list[tuple[RoleKind, Department | None]] = [(RoleKind.CLUB_HEAD, None)]
        if is_club_admin(user):
            club.append((RoleKind.CLUB_ADMIN, None))
        club.append((RoleKind.TRAINER, None))
        return club + [(kind, department) for department in departments for kind in DEPARTMENT_ASSIGNABLE]
    # Je verwalteter Abteilung (wenige), in der die Person zu den Personen der Abteilung gehört.
    # Personen, die nur als Gast zur Abteilung gehören, bekommen Abteilungsrollen nur vom Verein (Ruling R3).
    return [
        (kind, department)
        for department in managed_departments(user)
        if _in(_persons_of(department, provided=False), person)
        for kind in DEPARTMENT_ASSIGNABLE
    ]


def can_remove_role(user: AnyUser, assignment: RoleAssignment) -> bool:
    """Eine Rolle entziehen: wie ``assignable_roles`` (keine eigenen Rollen, Vereinsadministrator nur durch einen
    Vereinsadministrator). Der Verein entzieht auch Rollen in inaktiven Abteilungen. Die Rolle Gast endet nur über
    ihre Frist (Spec 6.11)."""
    person = assignment.person
    if person_of(user) is None or _is_own(user, person) or assignment.kind == RoleKind.GUEST:
        return False
    if is_club_manager(user):
        return assignment.kind != RoleKind.CLUB_ADMIN or is_club_admin(user)
    department = assignment.department
    return (
        department is not None
        and assignment.kind in DEPARTMENT_ASSIGNABLE
        and managed_departments(user).filter(pk=department.pk).exists()
    )


def _active_member_of(departments: QuerySet[Department], person: Person) -> bool:
    today = timezone.localdate()
    return (
        DepartmentMembership.objects.filter(person=person, department__in=departments, joined_on__lte=today)
        .filter(Q(left_on__isnull=True) | Q(left_on__gte=today))
        .exists()
    )


def can_link_representation(user: AnyUser, representative: Person, represented: Person) -> bool:
    """Manager des Vereins; Abteilungen nur, wenn die vertretene Person aktives Mitglied einer verwalteten Abteilung
    ist und beide ganz zu den verwalteten Abteilungen gehören (``is_within_scope``). Eigene Vertretungen verknüpft
    niemand selbst."""
    if person_of(user) is None or _is_own(user, representative) or _is_own(user, represented):
        return False
    if is_club_manager(user):
        return True
    return (
        _active_member_of(managed_departments(user), represented)
        and is_within_scope(user, representative)
        and is_within_scope(user, represented)
    )


def visible_departments(user: AnyUser, person: Person) -> QuerySet[Department]:
    """Abteilungen, deren Daten (Zeiträume, eigene Felder) der Benutzer bei der Person sieht: Manager des Vereins,
    die Person selbst und ihre Vertreter alle; sonst die verwalteten Abteilungen."""
    own = person_of(user)
    if own is None:
        return Department.objects.none()
    if is_club_manager(user) or own.pk == person.pk or _represents(own, person):
        return Department.objects.all()
    return managed_departments(user)


def fully_visible_ids(user: AnyUser) -> set[int]:
    """IDs der Personen, deren Abteilungsdaten der Benutzer vollständig sieht, ohne Manager des Vereins zu sein: die
    eigene und die vertretenen (wie ``visible_departments``)."""
    own = person_of(user)
    if own is None:
        return set()
    represented = Representation.objects.filter(representative=own).values_list("represented_id", flat=True)
    return {own.pk, *represented}


def can_link_any_representative(user: AnyUser, represented: Person) -> bool:
    """Darf der Benutzer der Person überhaupt einen Vertreter zuordnen? Für Anzeige und Formular; welcher Vertreter
    passt, prüft ``can_link_representation`` je Paar."""
    if person_of(user) is None or _is_own(user, represented):
        return False
    if is_club_manager(user):
        return True
    return _active_member_of(managed_departments(user), represented) and is_within_scope(user, represented)


def linkable_representatives(user: AnyUser, represented: Person) -> QuerySet[Person]:
    """Personen, die der Benutzer der Person als Vertreter zuordnen darf, als eine Abfrage – gleiche Bedingungen wie
    ``can_link_representation`` je Paar: ohne die eigene und die vertretene Person; bei Abteilungen nur Personen,
    die ganz zu den verwalteten Abteilungen gehören (``is_within_scope``)."""
    own = person_of(user)
    if own is None or not can_link_any_representative(user, represented):
        return Person.objects.none()
    excluded = [own.pk, represented.pk]
    if is_club_manager(user):
        return Person.objects.exclude(pk__in=excluded)
    managed = managed_departments(user)
    inside = _managed_persons(user, provided=False)
    others = Department.objects.filter(is_active=True).exclude(pk__in=managed.values("pk"))
    foreign_roles = RoleAssignment.objects.filter(Q(department__isnull=True) | ~Q(department__in=managed))
    foreign_represented = Representation.objects.exclude(represented__in=inside.values("pk"))
    return (
        inside.exclude(pk__in=excluded)
        .exclude(pk__in=foreign_roles.values("person_id"))
        .exclude(pk__in=_persons_of(others).values("pk"))
        .exclude(pk__in=foreign_represented.values("representative_id"))
    )


# Abteilungseinstellungen und Branding


def can_edit_field_values(user: AnyUser, department: Department, person: Person) -> bool:
    """Werte der eigenen Felder von ``person`` in ``department`` ändern: Leiter oder Administrator der Abteilung (bzw.
    des Vereins), nur für heute aktive Mitglieder der Abteilung und nie für die eigene Person (die eigenen Werte
    laufen über „Meine Daten“)."""
    own = person_of(user)
    if own is None or own.pk == person.pk:
        return False
    if not managed_departments(user).filter(pk=department.pk).exists():
        return False
    day = timezone.localdate()
    return (
        DepartmentMembership.objects.filter(person=person, department=department, joined_on__lte=day)
        .filter(Q(left_on__isnull=True) | Q(left_on__gte=day))
        .exists()
    )


def can_configure_department(user: AnyUser, department: Department) -> bool:
    """Abteilungsadministrator der Abteilung oder Vereinsadministrator."""
    return administered_departments(user).filter(pk=department.pk).exists()


def can_manage_departments(user: AnyUser) -> bool:
    """Abteilungen anlegen, umbenennen und sortieren."""
    return is_club_manager(user)


def can_edit_branding(user: AnyUser, department: Department | None) -> bool:
    if department is None:
        return is_club_admin(user)
    return can_configure_department(user, department)


# Veranstaltungen. ``department=None`` steht für den Verein als Veranstalter.


def can_manage_events(user: AnyUser, department: Department | None) -> bool:
    """Veranstaltungen des Veranstalters verwalten: Leiter oder Administrator der (aktiven) Abteilung bzw. des Vereins;
    Vereinsveranstaltungen nur der Verein."""
    if department is None:
        return is_club_manager(user)
    return managed_departments(user).filter(pk=department.pk).exists()


def can_configure_events(user: AnyUser, department: Department | None) -> bool:
    """Arten und Funktionen pflegen: Administrator der Abteilung bzw. Vereinsadministrator."""
    if department is None:
        return is_club_admin(user)
    return can_configure_department(user, department)


def is_trainer_for(person: Person, department: Department | None) -> bool:
    """Übungsleiter des Veranstalters: bei einer Abteilung mit der Rolle in dieser Abteilung, beim Verein mit
    irgendeiner Rolle Übungsleiter. Rollen in inaktiven Abteilungen zählen nicht."""
    roles = RoleAssignment.objects.filter(
        Q(department__isnull=True) | Q(department__is_active=True), person=person, kind=RoleKind.TRAINER
    )
    if department is not None:
        roles = roles.filter(department=department)
    return roles.exists()


def event_organizers(user: AnyUser) -> list[Department | None]:
    """Veranstalter, deren Veranstaltungen der Benutzer verwaltet: zuerst der Verein (``None``), dann die
    Abteilungen."""
    club: list[Department | None] = [None] if can_manage_events(user, None) else []
    return club + list(managed_departments(user))


# Freigaben


def is_self_approval(user: AnyUser, subject: Person) -> bool:
    """Ginge es um die eigene Sache: die Person selbst oder einer ihrer Vertreter."""
    own = person_of(user)
    if own is None:
        return False
    return own.pk == subject.pk or _represents(own, subject)


def can_approve(user: AnyUser, department: Department | None, subject: Person) -> bool:
    """Freigeben dürfen nur Leiter (Vereinsleiter, Abteilungsleiter der Abteilung), Administratoren nie. Eigene
    Sachen nur mit einer Abteilungsleiter-Rolle dieser Abteilung, die eigene Freigaben erlaubt; bei
    Vereinsveranstaltungen (``department=None``) nie."""
    own = person_of(user)
    if own is None:
        return False
    # Vereinsleiter auch für inaktive Abteilungen (z. B. Abrechnungen aus der Zeit davor).
    leader = is_club_head(user) or (department is not None and led_departments(user).filter(pk=department.pk).exists())
    if not leader:
        return False
    if not is_self_approval(user, subject):
        return True
    if department is None:
        return False
    return RoleAssignment.objects.filter(
        person=own, kind=RoleKind.DEPARTMENT_HEAD, department=department, allows_self_approval=True
    ).exists()
