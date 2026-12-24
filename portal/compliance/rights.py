"""Rechte der Erklärungen und Nachweise, aufbauend auf ``portal/people/rights.py``. ``department=None`` steht für den
Verein als Veranstalter."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from portal.club.models import Department
from portal.people import rights
from portal.people.models import Person, Representation, RoleAssignment, RoleKind

from . import audience
from .models import Audience, Kind, Proof, ProofStatus, Template


def can_manage_templates(user: Any, department: Department | None) -> bool:
    """Vorlagen pflegen: Leiter oder Administrator des Veranstalters; bei deaktivierten Abteilungen nur Vereinsleiter
    und -administratoren."""
    if rights.is_club_manager(user):
        return True
    return department is not None and rights.managed_departments(user).filter(pk=department.pk).exists()


def sees_organizer(user: Any, department: Department | None) -> bool:
    """Sieht den Veranstalter, ohne Vorlagen zu pflegen (Übungsleiter nach Spec 5.2): 403 statt 404."""
    person = rights.person_of(user)
    if person is None or (department is not None and not department.is_active):
        return False
    organizers = audience.organizers_of(timezone.localdate(), [person.pk]).get(person.pk, set())
    return audience.is_among(organizers, department.pk if department else None)


@dataclass(frozen=True)
class ReviewScope:
    """Was ein Benutzer prüfen und auf Papier erfassen darf, einmal geladen für viele Personen (Prüfliste). Die Regel
    entspricht ``people.rights.can_approve``: Vereinsleiter oder Leiter der Abteilung, Administratoren nie; eigene
    und vertretene Personen nur mit einer Abteilungsleiter-Rolle, die eigene Freigaben erlaubt, beim Verein nie."""

    club_head: bool
    led: frozenset[int]  # eigene Abteilungsleitungen aktiver Abteilungen (Vereinsleiter dürfen ohnehin alles)
    self_allowed: frozenset[int]
    own_ids: frozenset[int]

    ROLE_FIELDS = ("person_id", "kind", "department_id", "department__is_active", "allows_self_approval")

    @classmethod
    def build(cls, own_id: int, roles: Iterable[tuple[Any, ...]], represented: Iterable[int]) -> ReviewScope:
        """Aus geladenen Rollen (Zeilen wie ``ROLE_FIELDS``) und vertretenen Personen, ohne Abfrage."""
        rows = [row[1:] for row in roles]
        heads = [(dep, active, allowed) for kind, dep, active, allowed in rows if kind == RoleKind.DEPARTMENT_HEAD]
        return cls(
            club_head=any(kind == RoleKind.CLUB_HEAD for kind, *_ in rows),
            led=frozenset(dep for dep, active, _ in heads if active),
            self_allowed=frozenset(dep for dep, _, allowed in heads if allowed),
            own_ids=frozenset({own_id, *represented}),
        )

    @staticmethod
    def _roles(persons: Q) -> QuerySet[Any]:
        kinds = [RoleKind.CLUB_HEAD, RoleKind.DEPARTMENT_HEAD]
        return RoleAssignment.objects.filter(persons, kind__in=kinds).values_list(*ReviewScope.ROLE_FIELDS)

    @classmethod
    def of(cls, user: Any) -> ReviewScope | None:
        own = rights.person_of(user)
        if own is None:
            return None
        represented = Representation.objects.filter(representative=own).values_list("represented_id", flat=True)
        return cls.build(own.pk, cls._roles(Q(person=own)), represented)

    @classmethod
    def of_leaders(cls) -> dict[int, ReviewScope]:
        """Je Person mit aktivem Benutzer und Leiterrolle ihr Umfang, in zwei Abfragen (``notices.weekly``)."""
        roles: dict[int, list[tuple[Any, ...]]] = {}
        for row in cls._roles(Q(person__user__is_active=True)):
            roles.setdefault(row[0], []).append(row)
        represented: dict[int, list[int]] = {}
        links = Representation.objects.filter(representative_id__in=roles).values_list(
            "representative_id", "represented_id"
        )
        for representative, person in links:
            represented.setdefault(representative, []).append(person)
        return {pk: cls.build(pk, rows, represented.get(pk, [])) for pk, rows in roles.items()}

    @property
    def any(self) -> bool:
        return self.club_head or bool(self.led)

    def allows(self, template: Template, person_id: int, organizers: Callable[[], set[int | None]]) -> bool:
        """``organizers`` liefert die Veranstalter, bei denen die Person Übungsleiter ist (nur bei Bedarf)."""
        own = person_id in self.own_ids
        department = template.department_id
        if department is not None:
            if not (self.club_head or department in self.led):
                return False
            return not own or department in self.self_allowed
        if own:
            return False
        return self.club_head or bool(self.led & {pk for pk in organizers() if pk is not None})


def organizers_in(found: dict[int, set[int | None]], person_id: int) -> Callable[[], set[int | None]]:
    """``organizers`` für ``ReviewScope.allows`` aus vorab geladenen Veranstaltern (``audience.organizers_of``)."""
    return lambda: found.get(person_id, set())


def can_record(user: Any, template: Template, person: Person) -> bool:
    """Antworten der Person zur Vorlage auf Papier erfassen und löschen, Nachweise prüfen: nur Leiter, nie
    Administratoren (Spec 5.5). Vereinsvorlagen: Vereinsleiter oder Leiter einer Abteilung, in der die Person
    Übungsleiter ist. Eigene und vertretene Personen nach der Regel von ``people.rights.can_approve`` (Vereinsvorlagen
    damit nie)."""
    scope = ReviewScope.of(user)
    if scope is None:
        return False
    return scope.allows(
        template,
        person.pk,
        lambda: audience.organizers_of(timezone.localdate(), [person.pk]).get(person.pk, set()),
    )


def can_review(user: Any, proof: Proof) -> bool:
    """Nachweis prüfen: dieselbe Regel wie ``can_record``."""
    return can_record(user, proof.version.template, proof.person)


def reviews_any(user: Any) -> bool:
    """Menüpunkt „Nachweise prüfen“: Leiter (Verein oder aktive Abteilung), sobald es in ihrem Prüfbereich eine aktive
    Nachweis-Vorlage gibt (Vereinsleiter auch einer deaktivierten Abteilung mit offenen Nachweisen)."""
    return menu_flags(user)["reviews"]


def menu_flags(user: Any) -> dict[str, bool]:
    """Menüpunkte „Vorlagen“ (``templates``) und „Nachweise prüfen“ (``reviews``) in einer Abfrage."""
    person = rights.person_of(user)
    if person is None:
        return {"templates": False, "reviews": False}
    club = Q(kind__in=[RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN])
    department = Q(kind__in=[RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN], department__is_active=True)
    # Nachweis-Vorlagen im eigenen Prüfbereich: Vereinsvorlagen immer, Abteilungsvorlagen der eigenen Abteilung
    # (Vereinsleiter: jeder aktiven Abteilung und deaktivierter mit offenen Nachweisen – wie
    # ``proofs.review_organizers``, sonst fände sie niemand).
    proofs = Template.objects.filter(kind=Kind.PROOF, is_active=True)
    waiting = Proof.objects.filter(status=ProofStatus.SUBMITTED, version__template=OuterRef("pk"))
    club_proofs = proofs.filter(Q(department__isnull=True) | Q(department__is_active=True) | Exists(waiting))
    own_proofs = proofs.filter(Q(department__isnull=True) | Q(department=OuterRef("department")))
    rows = list(
        RoleAssignment.objects.filter(club | department, person=person)
        .annotate(any_proofs=Exists(club_proofs), own_proofs=Exists(own_proofs))
        .values_list("kind", "any_proofs", "own_proofs")
    )
    reviews = any(
        (kind == RoleKind.CLUB_HEAD and any_proofs) or (kind == RoleKind.DEPARTMENT_HEAD and own)
        for kind, any_proofs, own in rows
    )
    return {"templates": bool(rows), "reviews": reviews}


def template_organizers(user: Any) -> list[Department | None]:
    """Veranstalter, deren Vorlagen der Benutzer pflegt: zuerst der Verein (``None``), dann die aktiven Abteilungen;
    Vereinsleiter und -administratoren zusätzlich deaktivierte Abteilungen mit Vorlagen."""
    manager = rights.is_club_manager(user)
    club: list[Department | None] = [None] if manager else []
    found = club + list(rights.managed_departments(user))
    if manager:
        found += list(Department.objects.filter(is_active=False, compliance_templates__isnull=False).distinct())
    return found


# Personen mit Bezug zu einer Abteilung: als Übungsleiter, Mitglied oder Gast – alle, die eine
# Einwilligung betreffen kann.
DEPARTMENT_RELATIONS = (Audience.TRAINERS, Audience.DEPARTMENT_MEMBERS, Audience.GUESTS)


@dataclass(frozen=True)
class ConsentScope:
    """Für wen ein Benutzer Einwilligungen auf Papier erfassen darf (Spec 5.4), einmal geladen für viele Personen:
    Leiter und Administratoren des Veranstalters, bei Vereinsvorlagen Vereinsleiter und -administratoren, dazu Leiter
    und Administratoren einer Abteilung für deren Personen."""

    club: bool
    managed: frozenset[int]

    @classmethod
    def of(cls, user: Any) -> ConsentScope:
        if rights.is_club_manager(user):
            return cls(True, frozenset())
        return cls(False, frozenset(rights.managed_departments(user).values_list("pk", flat=True)))

    def allows(self, template: Template, departments: Callable[[], set[int]]) -> bool:
        """``departments`` liefert die Abteilungen, zu denen die Person gehört (nur bei Bedarf)."""
        if self.club:
            return True
        if not self.managed:
            return False
        if template.department_id is not None:
            return template.department_id in self.managed
        return bool(self.managed & departments())


def can_record_consent(user: Any, template: Template, person: Person) -> bool:
    """Einwilligung oder Widerruf auf Papier erfassen (``ConsentScope``). Ob die Vorlage sich an die Person richtet,
    prüft ``consents``."""
    return ConsentScope.of(user).allows(
        template,
        lambda: audience.groups(DEPARTMENT_RELATIONS, timezone.localdate(), [person.pk]).departments_of(person.pk),
    )
