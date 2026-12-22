"""Rechte der Erklärungen und Nachweise, aufbauend auf ``portal/people/rights.py``. ``department=None`` steht für den
Verein als Veranstalter."""

from __future__ import annotations

from typing import Any

from django.db.models import Q
from django.utils import timezone

from portal.club.models import Department
from portal.people import rights
from portal.people.models import Person, RoleAssignment, RoleKind

from . import audience
from .models import Template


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


def can_record(user: Any, template: Template, person: Person) -> bool:
    """Antworten der Person zur Vorlage auf Papier erfassen und löschen: wie Prüfen (Spec 5.5) nur Leiter, nie
    Administratoren. Vereinsvorlagen: Vereinsleiter oder Leiter einer Abteilung, in der die Person Übungsleiter ist.
    Eigene und vertretene Personen nach ``people.rights.can_approve`` (Vereinsvorlagen damit nie)."""
    if template.department is not None:
        return rights.can_approve(user, template.department, person)
    if rights.can_approve(user, None, person):
        return True
    if rights.is_self_approval(user, person):
        return False
    organizers = audience.organizers_of(timezone.localdate(), [person.pk]).get(person.pk, set())
    return rights.led_departments(user).filter(pk__in=[pk for pk in organizers if pk is not None]).exists()


def manages_any_templates(user: Any) -> bool:
    """Menüpunkt „Vorlagen“; in einer Abfrage."""
    person = rights.person_of(user)
    if person is None:
        return False
    club = Q(kind__in=[RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN])
    department = Q(kind__in=[RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN], department__is_active=True)
    return RoleAssignment.objects.filter(club | department, person=person).exists()


def template_organizers(user: Any) -> list[Department | None]:
    """Veranstalter, deren Vorlagen der Benutzer pflegt: zuerst der Verein (``None``), dann die aktiven Abteilungen;
    Vereinsleiter und -administratoren zusätzlich deaktivierte Abteilungen mit Vorlagen."""
    manager = rights.is_club_manager(user)
    club: list[Department | None] = [None] if manager else []
    found = club + list(rights.managed_departments(user))
    if manager:
        found += list(Department.objects.filter(is_active=False, compliance_templates__isnull=False).distinct())
    return found
