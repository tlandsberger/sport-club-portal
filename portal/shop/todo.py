"""Shop in „Zu tun“ (``portal.core.todo``) und in den Übersichten von Abteilung und Verein (``portal.core.overview``):
Bestellungen bezahlen (je Person der Familie) sowie, je Eigentümer zusammengefasst, Beträge bestätigen, beim
Partner-Shop bestellen und Lieferungen ausgeben. Rechte wie der Menüpunkt (``Offices.manages``). Vereinsleiter und
-administratoren sehen dazu offene Bestellungen deaktivierter Abteilungen (``rights.can_manage_orders``), damit sie
abgeschlossen oder storniert werden."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from django.db.models import Count, F, Q, QuerySet, Value
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Department
from portal.core import areas, overview
from portal.core.areas import Area, DepartmentFilter, Viewer
from portal.core.overview import Figure
from portal.core.todo import Todo, count_text, personal_label
from portal.events import family
from portal.people.models import Person
from portal.people.rights import Offices

from .models import Order, OrderRound, Shipment, open_orders_q

# Art der Zeile in ``_counts``: bezahlen (je Person), dann je Eigentümer die Aufgaben der Leitung
PAY = 0
# Seite, Text für eine bzw. mehrere
TASKS = {
    1: ("shop_rounds", "1 Bestellrunde: Beträge bestätigen", "{count} Bestellrunden: Beträge bestätigen"),
    2: (
        "shop_single_orders",
        "1 Einzelbestellung beim Partner-Shop bestellen",
        "{count} Einzelbestellungen beim Partner-Shop bestellen",
    ),
    3: ("shop_rounds", "1 Lieferung ausgeben", "{count} Lieferungen ausgeben"),
    # Deaktivierte Abteilungen (nur Vereinsleitung)
    4: (
        "shop_rounds",
        "1 offene Sammelbestellung abschließen oder stornieren",
        "{count} offene Sammelbestellungen abschließen oder stornieren",
    ),
    5: (
        "shop_single_orders",
        "1 offene Einzelbestellung abschließen oder stornieren",
        "{count} offene Einzelbestellungen abschließen oder stornieren",
    ),
}


def _grouped(rows: QuerySet[Any], kind: int, key: str, counted: str) -> QuerySet[Any]:
    """Zeilen ``(Art, Schlüssel, Anzahl)`` für die gemeinsame Abfrage."""
    grouped = rows.order_by().values(kind=Value(kind), key=F(key)).annotate(count=Count(counted, distinct=True))
    return grouped.values_list("kind", "key", "count")


def _managed_q(offices: Offices, field: str) -> Q | None:
    """Bedingung „Eigentümer, deren Shop der Benutzer verwaltet“ (``field``: Spalte mit der Abteilung), ohne Abfrage;
    ``None`` ohne Amt."""
    if offices.club_manager:
        return Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__is_active": True})
    ids = [department.pk for department in offices.departments if offices.manages(department)]
    return Q(**{f"{field}__in": ids}) if ids else None


def _management(offices: Offices) -> list[QuerySet[Any]]:
    orders_q = _managed_q(offices, "department")
    shipments_q = _managed_q(offices, "order__department")
    if orders_q is None or shipments_q is None:
        return []
    expired = Q(round__closed_at__isnull=False) | Q(round__closes_at__lte=timezone.now())
    unconfirmed = Order.objects.filter(
        orders_q, expired, round__isnull=False, confirmed_at__isnull=True, cancelled_at__isnull=True
    )
    to_order = Order.objects.filter(
        orders_q,
        round__isnull=True,
        cancelled_at__isnull=True,
        pk__in=Shipment.objects.filter(ordered_at__isnull=True).values("order_id"),
    )
    to_hand_out = Shipment.objects.filter(
        shipments_q,
        order__round__isnull=False,
        order__cancelled_at__isnull=True,
        delivered_at__isnull=False,
        handed_out_at__isnull=True,
    )
    queries = [
        _grouped(unconfirmed, 1, "department_id", "round_id"),
        _grouped(to_order, 2, "department_id", "pk"),
        _grouped(to_hand_out, 3, "order__department_id", "pk"),
    ]
    if offices.club_manager:
        inactive = Order.objects.filter(open_orders_q(), department__is_active=False)
        queries += [
            _grouped(inactive.filter(round__isnull=False), 4, "department_id", "pk"),
            _grouped(inactive.filter(round__isnull=True), 5, "department_id", "pk"),
        ]
    return queries


def todos(viewer: Viewer) -> Iterator[Todo]:
    """Alle Zahlen aus einer Abfrage."""
    persons = family.persons(viewer)
    due = Order.objects.filter(
        person_id__in=[person.pk for person in persons],
        confirmed_at__isnull=False,
        paid_at__isnull=True,
        cancelled_at__isnull=True,
    )
    queries = [_grouped(due, PAY, "person_id", "pk"), *_management(viewer.offices)]
    counts = {(kind, key): count for kind, key, count in queries[0].union(*queries[1:], all=True).order_by()}
    if not counts:
        return
    yield from _payments(viewer, persons, counts)
    yield from _owner_tasks(viewer, counts)


def _payments(viewer: Viewer, persons: list[Person], counts: dict[tuple[int, int | None], int]) -> Iterator[Todo]:
    url = reverse("my_orders")
    for person in persons:
        if count := counts.get((PAY, person.pk)):
            text = count_text(count, "1 Bestellung bezahlen", "{count} Bestellungen bezahlen")
            yield Todo(text, personal_label(viewer, family.names(viewer), person.pk), url)


def _owner_tasks(viewer: Viewer, counts: dict[tuple[int, int | None], int]) -> Iterator[Todo]:
    ids = {key for kind, key in counts if kind != PAY}
    if not ids:
        return
    departments = Department.objects.in_bulk([pk for pk in ids if pk is not None])
    owners: list[Department | None] = [None] if None in ids else []
    owners += sorted(departments.values(), key=lambda item: (item.position, item.name))
    for department in owners:
        key = None if department is None else department.pk
        for kind, (page, one, many) in TASKS.items():
            if count := counts.get((kind, key)):
                url, scope = areas.area_link(viewer, page, key)
                organizer = areas.CLUB_SCOPE if key is None else str(key)
                label = areas.organizer_label(department)
                if department is not None and not department.is_active:
                    label += " (deaktiviert)"
                yield Todo(count_text(count, one, many), label, url, scope, organizer)


def figures(area: Area, viewer: Viewer, department_filter: DepartmentFilter | None = None) -> Iterator[Figure]:
    """„Offene Bestellrunden“, „Unbezahlte Bestellungen“ (aus Runden) und „Unbezahlte Einzelbestellungen“ (bestätigt,
    nicht bezahlt), wo der Benutzer den Shop verwaltet. Gezählt wird, was die verlinkte Seite zeigt: ein Eigentümer,
    im Verein der Verein, mit Filter „Abteilung“ der gewählte."""
    if area.is_personal or not viewer.offices.manages(area.department):
        return
    # Ohne Eingrenzung der Eigentümer des Bereichs (``None`` = Verein).
    owned = overview.organizers_q("department", department_filter) or Q(department=area.department)
    rounds = OrderRound.objects.filter(owned, closed_at__isnull=True, closes_at__gt=timezone.now())
    unpaid = Order.objects.filter(owned, confirmed_at__isnull=False, paid_at__isnull=True, cancelled_at__isnull=True)

    def url(page: str) -> str:
        return overview.filter_query(reverse(page, args=[str(area.scope)]), department_filter)

    yield Figure("Offene Bestellrunden", rounds.count(), url("shop_rounds"))
    yield Figure("Unbezahlte Bestellungen", unpaid.filter(round__isnull=False).count(), url("shop_rounds"))
    single = unpaid.filter(round__isnull=True).count()
    yield Figure("Unbezahlte Einzelbestellungen", single, url("shop_single_orders"))
