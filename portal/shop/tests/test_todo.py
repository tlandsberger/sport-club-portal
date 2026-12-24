"""Shop in „Zu tun“ und in den Übersichten (``shop.todo``)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.club.models import Department
from portal.core import areas, overview, todo
from portal.core.areas import Viewer
from portal.events.tests import factories as f
from portal.people.models import RoleKind
from portal.people.services import assign_role

from .factories import make_order, order_round, product

pytestmark = pytest.mark.django_db


def fresh(user) -> User:
    return User.objects.select_related("person").get(pk=user.pk)


def confirmed(order, total="10.00"):
    order.confirmed_at, order.confirmed_total = timezone.now(), Decimal(total)
    order.save()
    return order


def steps(order, *names):
    order.shipments.update(**{f"{name}_at": timezone.now() for name in names})


def shop_todos(user) -> list:
    words = ("Bestell", "Einzelbestell", "Lieferung")
    return [item for item in todo.collect(fresh(user)) if any(word in item.text for word in words)]


def rows(user) -> list[tuple[str, str, str]]:
    return [(item.text, item.label, item.url) for item in shop_todos(user)]


def test_todo_texts_and_links(users, turnen, child):
    shirt = product(turnen, name="Shirt", price="10.00", single_order_allowed=True)
    closed = order_round(turnen, shirt, days=-1)
    make_order(shirt, child, closed)
    make_order(shirt, users["trainer"].person, closed)
    single = make_order(shirt, child)
    delivered = confirmed(make_order(shirt, users["turnen_admin"].person, order_round(turnen, shirt)))
    steps(delivered, "ordered", "delivered")
    rounds = reverse("shop_rounds", args=[turnen.pk])
    singles = reverse("shop_single_orders", args=[turnen.pk])
    assert rows(users["turnen_head"]) == [
        ("1 Bestellrunde: Beträge bestätigen", "Turnen", rounds),
        ("1 Einzelbestellung beim Partner-Shop bestellen", "Turnen", singles),
        ("1 Lieferung ausgeben", "Turnen", rounds),
    ]
    # Mitglied: unbestätigt zählt nicht, bezahlt und storniert auch nicht.
    assert rows(users["parent"]) == []
    confirmed(single)
    other = confirmed(make_order(shirt, child))
    mine = reverse("my_orders")
    assert [(text, url) for text, _, url in rows(users["parent"])] == [("2 Bestellungen bezahlen", mine)]
    other.paid_at = timezone.now()
    other.save()
    single.cancelled_at = timezone.now()
    single.save()
    assert rows(users["parent"]) == []
    assert rows(users["athletics_member"]) == []


def test_todo_pay_per_family_person(users, turnen, child):
    shirt = product(turnen, single_order_allowed=True)
    parent = users["turnen_admin"]
    f.represent(parent.person, child)
    confirmed(make_order(shirt, child))
    confirmed(make_order(shirt, parent.person))
    found = [item for item in shop_todos(parent) if "bezahlen" in item.text]
    assert [(item.text, item.area_scope) for item in found] == [("1 Bestellung bezahlen", None)] * 2
    assert len({item.label for item in found}) == 2


def test_todo_club_manager_sees_owners_with_filter_link(users, turnen):
    badge = product(None, name="Aufnäher", single_order_allowed=True)
    shirt = product(turnen, single_order_allowed=True)
    make_order(badge, users["trainer"].person)
    make_order(shirt, users["trainer"].person)
    found = shop_todos(users["club_head"])
    assert [(item.label, item.organizer, item.url) for item in found] == [
        ("Verein", "verein", reverse("shop_single_orders", args=["verein"])),
        ("Turnen", str(turnen.pk), reverse("shop_single_orders", args=["verein"]) + f"?abteilung={turnen.pk}"),
    ]
    turnen.is_active = False
    turnen.save()
    # Deaktivierte Abteilung: statt der Aufgaben der Leitung „abschließen oder stornieren“ (nur Vereinsleitung)
    found = shop_todos(users["club_head"])
    assert [(item.label, item.text) for item in found] == [
        ("Verein", "1 Einzelbestellung beim Partner-Shop bestellen"),
        ("Turnen (deaktiviert)", "1 offene Einzelbestellung abschließen oder stornieren"),
    ]
    assert shop_todos(users["turnen_head"]) == []


def test_todo_query_count(users, turnen):
    """Feste Zahl Abfragen bei 1 und 3 Abteilungen und 1 und 10 Bestellungen."""
    head = users["club_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)

    def add(department, count) -> None:
        shirt = product(department, name=f"Shirt {department.name} {count}", single_order_allowed=True)
        closed = order_round(department, shirt, days=-1)
        for index in range(count):
            member = f.member(department, first=f"M{department.pk}-{count}-{index}")
            f.represent(head.person, member)
            make_order(shirt, member, closed)
            confirmed(make_order(shirt, member))
            steps(make_order(shirt, member, order_round(department, shirt)), "ordered", "delivered")

    def count() -> int:
        from portal.shop import todo as shop_todo

        viewer = Viewer(fresh(head))
        areas.viewer_areas(viewer)
        with CaptureQueriesContext(connection) as queries:
            assert list(shop_todo.todos(viewer))
        return len(queries)

    add(turnen, 1)
    small = count()
    for index in range(2):
        add(Department.objects.create(name=f"Abteilung {index}", position=10 + index), 10)
    add(turnen, 9)
    assert count() == small
    assert small <= 10


def figures(user, scope, filtered: str | None = None) -> dict[str, tuple[int, str]]:
    viewer = Viewer(fresh(user))
    area = next(area for area in areas.viewer_areas(viewer) if area.scope == scope)
    chosen = None
    if filtered is not None:
        owners = [None, *Department.objects.filter(is_active=True)]
        keyed = {"verein" if item is None else str(item.pk): item for item in owners}
        chosen = areas.DepartmentFilter((), filtered, (keyed[filtered],) if filtered else tuple(owners))
    return {
        item.label: (item.value, item.url) for item in overview.figures(area, viewer, chosen) if "estell" in item.label
    }


def test_figures_respect_department_filter(users, turnen, child):
    """Ohne Eingrenzung zählt der Verein nur, was die verlinkte Seite zeigt: den Verein."""
    badge = product(None, name="Aufnäher", single_order_allowed=True)
    shirt = product(turnen, single_order_allowed=True)
    order_round(turnen, shirt)
    order_round(turnen, shirt, days=-1)
    club_round = order_round(None, badge)
    order_round(None, badge)
    confirmed(make_order(shirt, child))
    confirmed(make_order(shirt, child, order_round(turnen, shirt, days=-1)))
    make_order(shirt, users["trainer"].person)
    for person in (users["trainer"].person, users["turnen_admin"].person, child):
        confirmed(make_order(badge, person))
    confirmed(make_order(badge, child, club_round))
    club, singles = reverse("shop_rounds", args=["verein"]), reverse("shop_single_orders", args=["verein"])
    everything = figures(users["club_head"], "verein", "")
    assert everything == {
        "Offene Bestellrunden": (2, club),
        "Unbezahlte Bestellungen": (1, club),
        "Unbezahlte Einzelbestellungen": (3, singles),
    }
    assert figures(users["club_head"], "verein") == everything
    assert figures(users["club_head"], "verein", "verein") == {
        label: (value, f"{url}?abteilung=verein") for label, (value, url) in everything.items()
    }
    query = f"?abteilung={turnen.pk}"
    assert figures(users["club_head"], "verein", str(turnen.pk)) == {
        "Offene Bestellrunden": (1, club + query),
        "Unbezahlte Bestellungen": (1, club + query),
        "Unbezahlte Einzelbestellungen": (1, singles + query),
    }
    assert figures(users["turnen_head"], str(turnen.pk)) == {
        "Offene Bestellrunden": (1, reverse("shop_rounds", args=[turnen.pk])),
        "Unbezahlte Bestellungen": (1, reverse("shop_rounds", args=[turnen.pk])),
        "Unbezahlte Einzelbestellungen": (1, reverse("shop_single_orders", args=[turnen.pk])),
    }


def test_figure_links_show_the_counted_orders(users, turnen, child, client_for):
    shirt = product(turnen, single_order_allowed=True)
    round_ = order_round(turnen, shirt, days=-1)
    in_round = confirmed(make_order(shirt, child, round_))
    single = confirmed(make_order(shirt, child))
    client = client_for("turnen_head")
    assert in_round.number in client.get(reverse("shop_round", args=[turnen.pk, round_.pk])).text
    assert round_.name in client.get(reverse("shop_rounds", args=[turnen.pk])).text
    assert single.number in client.get(reverse("shop_single_orders", args=[turnen.pk])).text


def test_figures_query_count(users, turnen):
    """Feste Zahl Abfragen bei 1 und 3 Abteilungen und 1 und 10 Bestellungen."""
    from portal.shop import todo as shop_todo

    def add(department, count) -> None:
        shirt = product(department, name=f"Shirt {department.name} {count}", single_order_allowed=True)
        round_ = order_round(department, shirt)
        for index in range(count):
            member = f.member(department, first=f"F{department.pk}-{count}-{index}")
            confirmed(make_order(shirt, member, round_))
            confirmed(make_order(shirt, member))

    def queries_of(scope) -> int:
        viewer = Viewer(fresh(users["club_head"]))
        area = next(area for area in areas.viewer_areas(viewer) if area.scope == scope)
        assert viewer.offices
        with CaptureQueriesContext(connection) as queries:
            assert list(shop_todo.figures(area, viewer))
        return len(queries)

    add(turnen, 1)
    small = queries_of("verein")
    for index in range(2):
        add(Department.objects.create(name=f"Abteilung {index}", position=10 + index), 10)
    add(turnen, 9)
    assert queries_of("verein") == small
    assert small <= 3
