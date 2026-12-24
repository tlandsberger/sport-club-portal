"""Bestellungen deaktivierter Abteilungen: Vereinsleiter und -administratoren sehen und bearbeiten sie (Seite der
Bestellung, bestätigen, Haken, stornieren, offene Runden schließen), erreichbar im Verein über den Filter
„Abteilung“; Produkte, Runden und Einstellungen der Abteilung bleiben gesperrt."""

from __future__ import annotations

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.club.models import Department
from portal.core import todo
from portal.events.tests import factories as f
from portal.people.models import RoleKind
from portal.people.services import assign_role
from portal.shop import rights, services
from portal.shop.models import Order
from portal.shop.services import LineInput

from .factories import make_order, order_round, product

pytestmark = pytest.mark.django_db


@pytest.fixture
def shirt(turnen):
    return product(turnen, name="Shirt", price="10.00", single_order_allowed=True)


@pytest.fixture
def setup(users, turnen, child, shirt):
    """Offene Einzelbestellung und Bestellung einer geschlossenen Runde, danach Turnen deaktiviert."""
    round_ = order_round(turnen, shirt, days=-1)
    single = make_order(shirt, child)
    in_round = make_order(shirt, users["trainer"].person, round_)
    turnen.is_active = False
    turnen.save()
    return {"round": round_, "single": single, "in_round": in_round}


@pytest.fixture
def athletics_head(athletics):
    user = f.user_of(f.member(athletics, first="Leo"))
    assign_role(user.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    return User.objects.get(pk=user.pk)


def fresh(user) -> User:
    return User.objects.select_related("person").get(pk=user.pk)


def club_url(name, department, *args, **query) -> str:
    params = "&".join(f"{key}={value}" for key, value in {"abteilung": department.pk, **query}.items())
    return f"{reverse(name, args=['verein', *args])}?{params}"


def test_rights(users, turnen, athletics_head, setup):
    order = setup["single"]
    for name in ("club_head", "club_admin"):
        assert rights.can_manage_orders(users[name], turnen), name
        assert rights.can_manage_order(users[name], order), name
        assert not rights.can_manage_shop(users[name], turnen), name
    for user in (users["turnen_head"], users["turnen_admin"], users["trainer"], athletics_head):
        assert not rights.can_manage_orders(user, turnen)
        assert not rights.can_manage_order(user, order)
    # aktive Abteilungen und der Verein wie bisher
    assert rights.can_manage_orders(users["club_head"], None)
    assert not rights.can_manage_orders(users["turnen_head"], None)


def test_order_owners_only_with_open_orders(users, turnen, athletics, setup):
    assert rights.order_owners(users["club_admin"]) == [None, athletics, turnen]
    assert rights.order_owners(users["turnen_head"]) == []
    Order.objects.update(cancelled_at=timezone.now())
    assert rights.order_owners(users["club_admin"]) == [None, athletics]


def test_club_manager_handles_orders(users, client_for, turnen, setup):
    order, round_, in_round = setup["single"], setup["round"], setup["in_round"]
    client = client_for("club_head")
    for url in (
        club_url("shop_single_orders", turnen),
        club_url("shop_rounds", turnen),
        club_url("shop_round", turnen, round_.pk),
        club_url("shop_order_manage", turnen, order.pk),
        club_url("shop_round_export", turnen, round_.pk),
        club_url("shop_single_export", turnen),
    ):
        assert client.get(url).status_code == 200, url
    # Die Adresse unter dem Segment der Abteilung führt in den Verein mit Filter
    response = client.get(reverse("shop_order_manage", args=[turnen.pk, order.pk]))
    assert response.status_code == 302
    assert response.url == club_url("shop_order_manage", turnen, order.pk)
    # bestätigen, Haken, Positionen, stornieren
    data = {"total": "12,50", "payment_info": "Überweisung"}
    assert client.post(club_url("shop_order_confirm", turnen, order.pk), data).status_code == 302
    order.refresh_from_db()
    assert order.confirmed_total == 12.5
    line = order.lines.get()
    order.lines.update(quantity=3)  # Verringern geht (ergänzen nicht, eigener Test)
    assert client.post(club_url("shop_order_lines", turnen, order.pk), {f"l{line.pk}-quantity": "2"}).status_code == 302
    assert order.lines.get().quantity == 2
    shipment = order.shipments.get()
    step = {"step": "ordered", "value": "1", "shipment": shipment.pk}
    client.post(club_url("shop_order_step", turnen, order.pk), step)
    shipment.refresh_from_db()
    assert shipment.ordered_at is not None
    client.post(club_url("shop_order_manage_cancel", turnen, order.pk), {"confirmed": "1"})
    order.refresh_from_db()
    assert order.cancelled_at is not None
    # Runde: alle bestätigen, je Partner-Shop abhaken
    client.post(club_url("shop_round_confirm", turnen, round_.pk), {"payment_info": "Text"})
    in_round.refresh_from_db()
    assert in_round.confirmed_at is not None
    mark = {"partner": "Sporthaus Beispiel", "step": "ordered"}
    client.post(club_url("shop_round_mark", turnen, round_.pk), mark)
    assert in_round.shipments.get().ordered_at is not None


def test_products_rounds_and_settings_stay_locked(users, client_for, turnen, shirt, setup):
    round_ = setup["round"]
    client = client_for("club_admin")
    for url in (
        club_url("shop_manage", turnen),
        club_url("shop_settings", turnen),
        club_url("shop_product_new", turnen),
        club_url("shop_product_edit", turnen, shirt.pk),
        club_url("shop_round_new", turnen),
        club_url("shop_round_edit", turnen, round_.pk),
        club_url("shop_order_create", turnen),
    ):
        assert client.get(url).status_code == 404, url
    assert client.post(club_url("shop_product_deactivate", turnen, shirt.pk)).status_code == 404
    # und im Service: keine neue Bestellung
    with pytest.raises(PermissionDenied):
        services.create_for(users["trainer"].person, [LineInput(shirt, 1)], by=users["club_admin"])


def test_page_hides_locked_actions(users, client_for, turnen, setup):
    client = client_for("club_head")
    html = client.get(club_url("shop_single_orders", turnen)).content.decode()
    assert "Turnen (deaktiviert)" in html
    assert club_url("shop_manage", turnen) not in html and club_url("shop_settings", turnen) not in html
    assert "Bestellung anlegen" not in html
    html = client.get(club_url("shop_rounds", turnen)).content.decode()
    assert "Bestellrunde anlegen" not in html
    html = client.get(club_url("shop_round", turnen, setup["round"].pk)).content.decode()
    assert "Bestellrunde bearbeiten" not in html and "Bestellung anlegen" not in html
    assert "Runde schließen" not in html
    # aktive Abteilung: alles wie bisher
    html = client.get(reverse("shop_single_orders", args=["verein"])).content.decode()
    assert "Bestellung anlegen" in html and reverse("shop_manage", args=["verein"]) in html


def test_filter_offers_inactive_department_only_with_open_orders(users, client_for, turnen, setup):
    client = client_for("club_head")
    for name in ("shop_single_orders", "shop_rounds"):
        assert "Turnen (deaktiviert)" in client.get(reverse(name, args=["verein"])).content.decode(), name
    assert "Turnen (deaktiviert)" not in client.get(reverse("shop_manage", args=["verein"])).content.decode()
    assert "Turnen (deaktiviert)" not in client.get(reverse("shop_settings", args=["verein"])).content.decode()
    Order.objects.update(cancelled_at=timezone.now())
    assert "Turnen (deaktiviert)" not in client.get(reverse("shop_single_orders", args=["verein"])).content.decode()
    # Die Seite bleibt erreichbar (abgeschlossene Bestellungen)
    assert client.get(club_url("shop_single_orders", turnen)).status_code == 200


def test_others_get_404(users, client_for, turnen, athletics, athletics_head, setup):
    order, round_ = setup["single"], setup["round"]
    gets = [
        ("shop_single_orders", [turnen.pk]),
        ("shop_rounds", [turnen.pk]),
        ("shop_round", [turnen.pk, round_.pk]),
        ("shop_order_manage", [turnen.pk, order.pk]),
    ]
    posts = [
        ("shop_order_manage_cancel", [turnen.pk, order.pk], {"confirmed": "1"}),
        ("shop_round_confirm", [turnen.pk, round_.pk], {"payment_info": "x"}),
    ]
    from django.test import Client

    other = Client()
    other.force_login(athletics_head)
    clients = {name: client_for(name) for name in ("turnen_head", "turnen_admin", "trainer", "parent")}
    clients["athletics_head"] = other
    for name, client in clients.items():
        for url_name, args in gets:
            assert client.get(reverse(url_name, args=args)).status_code == 404, (name, url_name)
        for url_name, args, data in posts:
            assert client.post(reverse(url_name, args=args), data).status_code == 404, (name, url_name)
    assert Order.objects.filter(cancelled_at__isnull=False).count() == 0
    # Leiter der deaktivierten Abteilung auch nicht über den Service
    with pytest.raises(PermissionDenied):
        services.cancel_order(Order.objects.get(pk=round_.orders.get().pk), by=users["turnen_head"])
    with pytest.raises(PermissionDenied):
        services.confirm_all(round_, payment_info="x", by=users["turnen_admin"])


def shop_rows(user) -> list[tuple[str, str, str]]:
    return [
        (item.text, item.label, item.url)
        for item in todo.collect(fresh(user))
        if "Sammelbestell" in item.text or "Einzelbestell" in item.text
    ]


def test_todo_for_club_managers(users, turnen, setup):
    singles = club_url("shop_single_orders", turnen)
    rounds = club_url("shop_rounds", turnen)
    expected = [
        ("1 offene Sammelbestellung abschließen oder stornieren", "Turnen (deaktiviert)", rounds),
        ("1 offene Einzelbestellung abschließen oder stornieren", "Turnen (deaktiviert)", singles),
    ]
    assert shop_rows(users["club_head"]) == expected
    assert shop_rows(users["club_admin"]) == expected
    assert shop_rows(users["turnen_head"]) == []
    assert shop_rows(users["turnen_admin"]) == []
    setup["single"].cancelled_at = timezone.now()
    setup["single"].save()
    assert shop_rows(users["club_head"]) == expected[:1]


def test_todo_query_count_with_inactive_departments(users, turnen):
    head = users["club_head"]

    def add(name) -> None:
        department = Department.objects.create(name=name, position=9)
        shirt = product(department, name=f"Shirt {name}", single_order_allowed=True)
        make_order(shirt, f.member(department, first=name))
        make_order(shirt, f.member(department, first=f"{name}2"), order_round(department, shirt, days=-1))
        department.is_active = False
        department.save()

    def count() -> int:
        user = fresh(head)
        with CaptureQueriesContext(connection) as queries:
            list(todo.collect(user))
        return len(queries)

    add("Schwimmen")
    small = count()
    add("Rudern")
    add("Segeln")
    assert count() == small


def test_lines_only_decrease_in_inactive_department(users, client_for, turnen, shirt, setup):
    """Positionen ändern: in deaktivierten Abteilungen nur verringern oder entfernen, nichts ergänzen."""
    order = setup["single"]
    line = order.lines.get()
    head = users["club_head"]
    with pytest.raises(ValidationError, match="deaktiviert"):
        services.update_lines(order, [services.KeptLine(line, 2)], by=head)
    with pytest.raises(ValidationError, match="deaktiviert"):
        services.update_lines(order, [services.KeptLine(line, 1), LineInput(shirt, 1)], by=head)
    assert order.lines.get().quantity == 1
    # Verringern und Entfernen gehen
    bigger = make_order(shirt, users["trainer"].person, quantity=3)
    item = bigger.lines.get()
    assert services.update_lines(bigger, [services.KeptLine(item, 1)], by=head).changed
    # Formular ohne Zeilen „Weitere Position“
    html = client_for("club_head").get(club_url("shop_order_manage", turnen, order.pk)).content.decode()
    assert "Positionen ändern" in html and "Weitere Position" not in html
    response = client_for("club_head").post(
        club_url("shop_order_lines", turnen, order.pk), {f"l{line.pk}-quantity": "2"}
    )
    assert "deaktiviert" in response.content.decode()
    assert order.lines.get().quantity == 1


@pytest.mark.parametrize("closer", ["club_head", "club_admin"])
def test_club_manager_closes_open_round(users, client_for, turnen, shirt, child, closer):
    """Eine noch offene Runde schließt die Vereinsleitung vorzeitig; die Leitung der deaktivierten Abteilung nicht."""
    open_round = order_round(turnen, shirt, name="Frühjahr", days=5)
    make_order(shirt, child, open_round)
    turnen.is_active = False
    turnen.save()
    url = club_url("shop_round_close", turnen, open_round.pk)
    page = club_url("shop_round", turnen, open_round.pk)
    for name in ("turnen_head", "turnen_admin"):
        assert client_for(name).post(reverse("shop_round_close", args=[turnen.pk, open_round.pk])).status_code == 404
    open_round.refresh_from_db()
    assert open_round.closed_at is None
    client = client_for(closer)
    assert "Runde schließen" in client.get(page).content.decode()
    assert client.post(url).status_code == 302
    open_round.refresh_from_db()
    assert open_round.closed_at is not None
    # Wieder öffnen und Bearbeiten bleiben gesperrt
    assert client.post(club_url("shop_round_reopen", turnen, open_round.pk)).status_code == 404
    assert client.get(club_url("shop_round_edit", turnen, open_round.pk)).status_code == 404
