"""Rechte im Shop, auf Basis von ``portal.people.rights``.

- **Shop verwalten** (Produkte, Runden, Bestellungen, Einstellungen): wie ``people.rights.can_manage_events`` –
  Leiter und Administratoren der aktiven Abteilung, Vereinsprodukte nur Vereinsleiter und -administratoren. Das
  Bestätigen eines Betrags ist keine Freigabe (ADR 0006), deshalb auch Administratoren; wer verwaltet, bearbeitet
  auch eigene Bestellungen und die vertretener Personen.
- **Bestellungen bearbeiten** (Seite der Bestellung, bestätigen, Haken, stornieren): wer den Shop verwaltet; bei
  deaktivierten Abteilungen Vereinsleiter und -administratoren (wie Veranstaltungen deaktivierter Abteilungen,
  ADR 0008), damit offene Bestellungen dort nicht liegen bleiben. Produkte, Runden und Einstellungen der Abteilung
  bleiben gesperrt, neue Bestellungen gibt es dort nicht.
- **Bestellen** für die eigene Person und vertretene Personen, die heute aktive Mitglieder der Abteilung bzw. des
  Vereins sind; nie bei deaktivierten Abteilungen.
- **Bestellungen sehen:** die Person selbst, ihre (heutigen) Vertreter und wer den Shop des Eigentümers verwaltet.

Ansichten: außerhalb der Sicht 404, sichtbar ohne Recht 403.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q, QuerySet
from django.utils import timezone

from portal.club.models import Department
from portal.people import rights as people_rights
from portal.people.models import ClubMembership, DepartmentMembership, Person, Representation

from .models import Order, open_orders_q


def can_manage_shop(user: Any, department: Department | None) -> bool:
    return people_rights.can_manage_events(user, department)


def managed_owners(user: Any) -> list[Department | None]:
    """Eigentümer, deren Shop der Benutzer verwaltet: zuerst der Verein (``None``), dann die Abteilungen."""
    return people_rights.event_organizers(user)


def can_manage_orders(user: Any, department: Department | None) -> bool:
    """Bestellungen des Eigentümers bearbeiten: wie ``can_manage_shop``, bei deaktivierten Abteilungen Vereinsleiter
    und -administratoren."""
    if department is not None and not department.is_active:
        return people_rights.is_club_manager(user)
    return can_manage_shop(user, department)


def order_owners(user: Any) -> list[Department | None]:
    """Eigentümer, deren Bestellungen der Benutzer bearbeitet, für den Filter „Abteilung“ der Reiter „Bestellrunden“
    und „Einzelbestellungen“: ``managed_owners``, bei Vereinsleitern und -administratoren dazu deaktivierte
    Abteilungen mit offenen Bestellungen (sonst fände sie niemand)."""
    owners = managed_owners(user)
    if not people_rights.is_club_manager(user):
        return owners
    open_orders = Order.objects.filter(open_orders_q(), department__is_active=False)
    inactive = Department.objects.filter(pk__in=open_orders.values("department_id")).order_by("position", "name")
    return [*owners, *inactive]


def family_ids_q(own: Person, field: str = "person_id") -> Q:
    """Bedingung „die eigene oder eine (heute) vertretene Person“ als Unterabfrage, ohne eigene Abfrage."""
    represented = Representation.objects.filter(representative=own).values("represented_id")
    return Q(**{field: own.pk}) | Q(**{f"{field}__in": represented})


def visible_orders(user: Any) -> QuerySet[Order]:
    """Eigene Bestellungen und die vertretener Personen (ohne die, die der Benutzer nur als Leitung sieht)."""
    own = people_rights.person_of(user)
    if own is None:
        return Order.objects.none()
    return Order.objects.filter(family_ids_q(own))


def own_person_ids(user: Any) -> list[int]:
    """Die eigene Person und die vertretenen Personen (heute), als IDs; ohne Person leer."""
    own = people_rights.person_of(user)
    if own is None:
        return []
    represented = Representation.objects.filter(representative=own).values_list("represented_id", flat=True)
    return [own.pk, *(pk for pk in represented if pk != own.pk)]


def current_membership_q() -> Q:
    """Bedingung „Mitgliedschaft gilt heute“ für ``ClubMembership`` und ``DepartmentMembership`` – die eine Quelle für
    „aktives Mitglied“ im Shop (``active_member_q``, ``catalog.products_for``)."""
    today = timezone.localdate()
    return Q(joined_on__lte=today) & (Q(left_on__isnull=True) | Q(left_on__gte=today))


def active_member_q(department: Department | None, field: str = "pk") -> Q:
    """Bedingung „heute aktives Mitglied der Abteilung bzw. des Vereins“ für Personen (``field``: Spalte mit der
    Person-ID)."""
    rows: Any = (
        ClubMembership.objects.all()
        if department is None
        else DepartmentMembership.objects.filter(department=department)
    )
    rows = rows.filter(current_membership_q())
    return Q(**{f"{field}__in": rows.values("person_id")})


def members(department: Department | None) -> QuerySet[Person]:
    """Personen, die bei diesem Eigentümer bestellen dürfen (für die Leitung): heute aktive Mitglieder der Abteilung
    bzw. des Vereins; bei deaktivierten Abteilungen niemand."""
    if department is not None and not department.is_active:
        return Person.objects.none()
    return Person.objects.filter(active_member_q(department)).order_by("last_name", "first_name", "pk")


def may_order(person: Person, department: Department | None) -> bool:
    return members(department).filter(pk=person.pk).exists()


def orderable_persons(user: Any, department: Department | None) -> list[Person]:
    """Personen, für die der Benutzer bei diesem Eigentümer bestellen darf: die eigene und vertretene Personen, die
    heute aktive Mitglieder der Abteilung bzw. des Vereins sind; bei deaktivierten Abteilungen niemand. Die eigene
    Person zuerst, dann nach Namen."""
    if department is not None and not department.is_active:
        return []
    ids = own_person_ids(user)
    if not ids:
        return []
    found = list(Person.objects.filter(active_member_q(department), pk__in=ids).order_by("last_name", "first_name"))
    return sorted(found, key=lambda person: person.pk != ids[0])


def orderable_by_owner(user: Any) -> tuple[list[Person], dict[int | None, list[Person]]]:
    """Wie ``orderable_persons`` für alle Eigentümer zugleich, mit fester Zahl Abfragen: die eigene und vertretene
    Personen (eigene zuerst) und je Abteilungs-ID (``None`` = Verein) die, für die der Benutzer dort bestellen darf."""
    ids = own_person_ids(user)
    if not ids:
        return [], {}
    persons = sorted(
        Person.objects.filter(pk__in=ids).order_by("last_name", "first_name"), key=lambda person: person.pk != ids[0]
    )
    club = ClubMembership.objects.filter(current_membership_q(), person_id__in=ids)
    departments = DepartmentMembership.objects.filter(
        current_membership_q(), person_id__in=ids, department__is_active=True
    )
    members: dict[int | None, set[int]] = {None: set(club.values_list("person_id", flat=True))}
    for department_id, person_id in departments.values_list("department_id", "person_id"):
        members.setdefault(department_id, set()).add(person_id)
    return persons, {key: [person for person in persons if person.pk in found] for key, found in members.items()}


def can_view_order(user: Any, order: Order) -> bool:
    """Die Person selbst, ihre Vertreter (heute) und wer den Shop des Eigentümers verwaltet."""
    if people_rights.person_of(user) is None:
        return False
    return order.person_id in own_person_ids(user) or can_manage_order(user, order)


def can_manage_order(user: Any, order: Order) -> bool:
    """Bestellung bearbeiten, bestätigen, abhaken, stornieren: wer den Shop des Eigentümers verwaltet (auch eigene);
    bei deaktivierten Abteilungen Vereinsleiter und -administratoren (``can_manage_orders``)."""
    return can_manage_orders(user, order.department)
