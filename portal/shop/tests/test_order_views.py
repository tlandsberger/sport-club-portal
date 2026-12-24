"""Seiten: Bestellen unter „Ich“, eigene Bestellungen, Bestellrunden der Verwaltung, Produktbild für Besteller."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Department
from portal.people.models import DepartmentMembership, Representation
from portal.shop import services
from portal.shop.models import Order, OrderRound, Shipment
from portal.shop.services import LineInput

from .factories import order_round, order_with_line, product, variant

pytestmark = pytest.mark.django_db

NOTICE = (
    "Preise und Versandkosten können sich ändern. Den endgültigen Betrag bestätigt die Leitung nach der Bestellung."
)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def shirt(turnen):
    item = product(turnen, name="Shirt", price="10.00", note_label="Namensdruck", single_order_allowed=True)
    variant(item, "M")
    variant(item, "XL", price="12.00", position=1)
    return item


@pytest.fixture
def round_(turnen, shirt):
    return order_round(turnen, shirt)


def rows(item, *entries, count=3):
    """POST-Daten des Bestellformulars: je Zeile (Variante, Anzahl, Freitext)."""
    data = {}
    for index in range(count):
        chosen, quantity, note = entries[index] if index < len(entries) else ("", "", "")
        data[f"p{item.pk}-{index}-variant"] = chosen
        data[f"p{item.pk}-{index}-quantity"] = quantity
        data[f"p{item.pk}-{index}-note"] = note
    return data


def test_my_shop_offers_rounds_and_single_orders_per_person(client_for, turnen, shirt, round_, child, users):
    page = client_for("parent").get(reverse("my_shop")).content.decode()
    assert "Winter" in page and NOTICE in page
    assert reverse("shop_round_order", args=[round_.pk, child.pk]) in page
    assert reverse("shop_single_order", args=[turnen.pk, child.pk]) in page
    other = client_for("athletics_member").get(reverse("my_shop")).content.decode()
    assert "Winter" not in other


def test_order_views_rights(client_for, users, turnen, shirt, round_, child):
    parent = client_for("parent")
    form_url = reverse("shop_round_order", args=[round_.pk, child.pk])
    page = parent.get(form_url)
    assert page.status_code == 200 and NOTICE in page.content.decode()
    medium = shirt.variants.first()
    response = parent.post(form_url, rows(shirt, (str(medium.pk), "2", "Kim")))
    order = Order.objects.get()
    assert response.status_code == 302 and response["Location"] == reverse("my_order", args=[order.pk])
    assert order.person == child and order.created_by == users["parent"] and order.estimated_total == Decimal("20.00")

    detail_url = reverse("my_order", args=[order.pk])
    detail = parent.get(detail_url).content.decode()
    assert NOTICE in detail and order.number in detail and "Kim" in detail and "vorläufig" in detail
    assert order.number in parent.get(reverse("my_orders")).content.decode()
    # Vorhandene Positionen sind vorbelegt
    assert 'value="Kim"' in parent.get(form_url).content.decode()

    # Fremde sehen nichts, die Leitung schon
    for name in ("athletics_member", "trainer"):
        assert client_for(name).get(detail_url).status_code == 404
        assert client_for(name).post(reverse("shop_order_cancel", args=[order.pk])).status_code == 404
        assert client_for(name).get(form_url).status_code == 404
    assert client_for("turnen_head").get(detail_url).status_code == 200

    Representation.objects.filter(represented=child).delete()
    assert parent.get(detail_url).status_code == 404
    assert parent.get(form_url).status_code == 404
    assert parent.post(form_url, rows(shirt, (str(medium.pk), "5", ""))).status_code == 404
    assert order.number not in parent.get(reverse("my_orders")).content.decode()
    order.refresh_from_db()
    assert order.lines.get().quantity == 2 and not order.cancelled_at


def test_confirmed_order_shows_payment_info_without_notice(client_for, users, turnen, child):
    order = order_with_line(product(turnen), child)
    url = reverse("my_order", args=[order.pk])
    assert NOTICE in client_for("parent").get(url).content.decode()
    order.confirmed_at, order.confirmed_total = timezone.now(), Decimal("41.00")
    order.payment_info = "Bitte an die Abteilung überweisen."
    order.save()
    page = client_for("parent").get(url).content.decode()
    assert NOTICE not in page
    assert "41,00 €" in page and "Bitte an die Abteilung überweisen." in page and "zu bezahlen" in page


def test_order_form_errors_keep_nothing(client_for, turnen, shirt, round_, child):
    parent = client_for("parent")
    url = reverse("shop_round_order", args=[round_.pk, child.pk])
    medium = str(shirt.variants.first().pk)
    for data, message in [
        (rows(shirt), "mindestens ein Produkt"),
        (rows(shirt, ("", "1", "")), "Wähle eine Variante"),
        (rows(shirt, (medium, "", "Kim")), "Gib die Anzahl an"),
    ]:
        page = parent.post(url, data)
        assert page.status_code == 200 and message in page.content.decode()
    assert not Order.objects.exists()


def test_order_form_after_deadline(client_for, turnen, shirt, round_, child):
    parent = client_for("parent")
    url = reverse("shop_round_order", args=[round_.pk, child.pk])
    assert parent.get(url).status_code == 200
    OrderRound.objects.filter(pk=round_.pk).update(closes_at=timezone.now() - timedelta(minutes=1))
    response = parent.post(url, rows(shirt, (str(shirt.variants.first().pk), "1", "")))
    assert response.status_code == 200 and "Die Bestellrunde ist geschlossen." in response.content.decode()
    assert not Order.objects.exists()


def test_order_form_product_gone_meanwhile(client_for, turnen, shirt, child):
    cap = product(turnen, name="Kappe")
    round_ = order_round(turnen, shirt, cap)
    cap.is_active = False
    cap.save()
    data = rows(shirt, (str(shirt.variants.first().pk), "1", "")) | {f"p{cap.pk}-0-quantity": "1"}
    response = client_for("parent").post(reverse("shop_round_order", args=[round_.pk, child.pk]), data)
    assert response.status_code == 200 and "nicht mehr bestellbar" in response.content.decode()
    assert not Order.objects.exists()


def test_single_order_view(client_for, users, turnen, shirt, child):
    parent = client_for("parent")
    url = reverse("shop_single_order", args=[turnen.pk, child.pk])
    page = parent.get(url).content.decode()
    assert NOTICE in page and reverse("people:my_data") + f"?person={child.pk}" in page
    child.street, child.postal_code, child.city = "Musterweg 1", "12345", "Musterstadt"
    child.save()
    medium = str(shirt.variants.first().pk)
    response = parent.post(url, rows(shirt, (medium, "1", "")))
    order = Order.objects.get()
    assert response.status_code == 302 and order.round is None and order.address["city"] == "Musterstadt"
    assert "Musterweg 1" in parent.get(reverse("my_order", args=[order.pk])).content.decode()
    assert client_for("athletics_member").get(url).status_code == 404
    assert parent.get(reverse("shop_single_order", args=["verein", child.pk])).status_code == 404  # nichts einzeln
    assert client_for("trainer").get(url).status_code == 404  # fremde Person


def test_my_orders_filter_by_person(client_for, users, turnen, child):
    head = users["turnen_head"]
    Representation.objects.create(representative=head.person, represented=child)
    own = order_with_line(product(turnen), head.person)
    other = order_with_line(product(turnen, name="Kappe"), child)
    client = client_for("turnen_head")
    page = client.get(reverse("my_orders")).content.decode()
    assert own.number in page and other.number in page
    page = client.get(reverse("my_orders"), {"person": child.pk}).content.decode()
    assert own.number not in page and other.number in page


def test_cancel_view(client_for, turnen, shirt, round_, child, users):
    order = services.place_order(
        person=child, lines=[LineInput(shirt.variants.first(), 1)], by=users["parent"], round=round_
    )
    parent = client_for("parent")
    url = reverse("shop_order_cancel", args=[order.pk])
    assert parent.get(url).status_code == 405
    parent.post(url)  # ohne Bestätigung: Rückfrage
    order.refresh_from_db()
    assert not order.cancelled_at
    assert parent.post(url, {"confirmed": "1"}).status_code == 302
    order.refresh_from_db()
    assert order.cancelled_at


def test_image_for_orderer_of_inactive_product(client_for, users, turnen, child, png_bytes):
    item = product(turnen, is_active=False)
    item.image.save("bild.png", SimpleUploadedFile("bild.png", png_bytes))
    url = reverse("shop_product_image", args=[item.pk])
    assert client_for("parent").get(url).status_code == 404
    order_with_line(item, child)
    assert client_for("parent").get(url).status_code == 200
    assert client_for("trainer").get(url).status_code == 404
    Representation.objects.filter(represented=child).delete()
    assert client_for("parent").get(url).status_code == 404


def round_data(item, **extra):
    closes = timezone.localtime(timezone.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M")
    return {"name": "Frühling", "closes_at": closes, "products": [str(item.pk)], **extra}


def test_round_management_pages(client_for, turnen, shirt):
    head = client_for("turnen_head")
    new_url = reverse("shop_round_new", args=[turnen.pk])
    assert head.get(new_url).status_code == 200
    response = head.post(new_url, round_data(shirt))
    assert response.status_code == 302 and response["Location"] == reverse("shop_rounds", args=[turnen.pk])
    item = OrderRound.objects.get()
    assert list(item.products.all()) == [shirt] and item.department == turnen
    assert "Frühling" in head.get(reverse("shop_rounds", args=[turnen.pk])).content.decode()

    edit_url = reverse("shop_round_edit", args=[turnen.pk, item.pk])
    assert head.get(edit_url).status_code == 200
    assert head.post(edit_url, round_data(shirt, name="Sommer")).status_code == 302
    assert head.post(reverse("shop_round_close", args=[turnen.pk, item.pk])).status_code == 302
    item.refresh_from_db()
    assert item.name == "Sommer" and item.closed_at
    assert "Wieder öffnen" in head.get(edit_url).content.decode()
    closes = round_data(shirt)["closes_at"]
    assert head.post(reverse("shop_round_reopen", args=[turnen.pk, item.pk]), {"closes_at": closes}).status_code == 302
    item.refresh_from_db()
    assert item.is_open


@pytest.mark.parametrize(
    ("url_name", "method", "needs_round"),
    [
        ("shop_round_new", "get", False),
        ("shop_round_new", "post", False),
        ("shop_round_edit", "get", True),
        ("shop_round_edit", "post", True),
        ("shop_round_close", "post", True),
        ("shop_round_reopen", "post", True),
    ],
)
def test_round_views_rights(client_for, turnen, athletics, shirt, round_, url_name, method, needs_round):
    club_item = product(None, name="Schal")
    club_round = order_round(None, club_item, name="Verein")
    foreign = order_round(athletics, product(athletics, name="Spikes"), name="Fremd")

    def call(name, scope, item):
        args = [scope, item.pk] if needs_round else [scope]
        client = client_for(name)
        url = reverse(url_name, args=args)
        return client.get(url) if method == "get" else client.post(url, round_data(shirt, name="Geändert"))

    def state():
        return list(OrderRound.objects.order_by("pk").values_list("name", "closed_at", "closes_at"))

    before = state()
    for name in ("trainer", "parent", "athletics_member"):
        assert call(name, turnen.pk, round_).status_code == 404, name
    assert call("turnen_head", "verein", club_round).status_code == 403
    if needs_round:
        assert call("turnen_head", turnen.pk, foreign).status_code == 404
        assert call("turnen_head", turnen.pk, club_round).status_code == 404
    assert state() == before


def _queries(client, url):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return len(queries), response.content.decode()


def _owner_with_round(index, child, by):
    """Weitere Abteilung mit Produkt, offener Runde und Bestellung des Kindes."""
    department = Department.objects.create(name=f"Abteilung {index}", position=10 + index)
    DepartmentMembership.objects.create(person=child, department=department, joined_on=date(2020, 1, 1))
    item = product(department, name=f"Produkt {index}", single_order_allowed=True)
    round_ = order_round(department, item, name=f"Runde {index}")
    services.place_order(person=child, lines=[LineInput(item, 1)], by=by, round=round_)
    return department, item


def test_my_shop_query_count_per_departments(client_for, users, child):
    """Feste Zahl Abfragen, unabhängig von der Zahl der Abteilungen."""
    client = client_for("parent")
    url = reverse("my_shop")
    _owner_with_round(1, child, users["parent"])
    client.get(url)
    small, _ = _queries(client, url)
    for index in (2, 3):
        _owner_with_round(index, child, users["parent"])
    large, page = _queries(client, url)
    assert "Runde 3" in page
    assert large == small, (small, large)


def test_my_shop_query_count_per_rounds(client_for, users, child):
    client = client_for("parent")
    url = reverse("my_shop")
    department, item = _owner_with_round(1, child, users["parent"])
    client.get(url)
    small, _ = _queries(client, url)
    for name in ("Zweite", "Dritte"):
        round_ = order_round(department, item, name=name)
        services.place_order(person=child, lines=[LineInput(item, 1)], by=users["parent"], round=round_)
    large, page = _queries(client, url)
    assert "Dritte" in page
    assert large == small, (small, large)


def test_my_orders_query_count(client_for, turnen, child):
    client = client_for("parent")
    url = reverse("my_orders")
    item = product(turnen)

    def add():
        order = order_with_line(item, child)
        order.round = order_round(turnen, item)
        order.save()
        Shipment.objects.create(order=order, partner=item.partner)

    add()
    client.get(url)
    small, _ = _queries(client, url)
    for _index in range(9):
        add()
    large, page = _queries(client, url)
    assert "10 Bestellungen" in page
    assert large == small, (small, large)


def test_left_member_sees_order_but_cannot_change(client_for, users, turnen, shirt, round_):
    user = users["trainer"]
    medium = shirt.variants.first()
    order = services.place_order(person=user.person, lines=[LineInput(medium, 1)], by=user, round=round_)
    DepartmentMembership.objects.filter(person=user.person).update(left_on=timezone.localdate() - timedelta(days=1))
    client = client_for("trainer")
    form_url = reverse("shop_round_order", args=[round_.pk, user.person.pk])
    page = client.get(reverse("my_order", args=[order.pk]))
    assert page.status_code == 200 and form_url not in page.content.decode()
    assert client.get(form_url).status_code == 404
    assert client.post(form_url, rows(shirt, (str(medium.pk), "5", ""))).status_code == 404
    assert order.lines.get().quantity == 1


def test_manager_of_other_department_sees_nothing(client_for, users, athletics, child):
    order = order_with_line(product(athletics, name="Spikes"), users["athletics_member"].person)
    client = client_for("turnen_head")
    assert client.get(reverse("my_order", args=[order.pk])).status_code == 404
    assert client.post(reverse("shop_order_cancel", args=[order.pk]), {"confirmed": "1"}).status_code == 404
    order.refresh_from_db()
    assert not order.cancelled_at


def test_manager_cancels_confirmed_order(client_for, turnen, child):
    order = order_with_line(product(turnen), child)
    Order.objects.filter(pk=order.pk).update(confirmed_at=timezone.now(), confirmed_total=order.estimated_total)
    url = reverse("my_order", args=[order.pk])
    cancel_url = reverse("shop_order_cancel", args=[order.pk])
    assert cancel_url not in client_for("parent").get(url).content.decode()
    head = client_for("turnen_head")
    assert cancel_url in head.get(url).content.decode()
    assert head.post(cancel_url, {"confirmed": "1"}).status_code == 302
    order.refresh_from_db()
    assert order.cancelled_at


def test_reopen_deadline_only_required_when_expired(client_for, turnen, shirt, round_):
    head = client_for("turnen_head")
    edit_url = reverse("shop_round_edit", args=[turnen.pk, round_.pk])
    reopen_url = reverse("shop_round_reopen", args=[turnen.pk, round_.pk])
    head.post(reverse("shop_round_close", args=[turnen.pk, round_.pk]))
    form = head.get(edit_url).context["reopen_form"]
    assert not form.fields["closes_at"].required
    assert form["closes_at"].value() == timezone.localtime(round_.closes_at).replace(tzinfo=None, microsecond=0)
    assert head.post(reopen_url, {"closes_at": ""}).status_code == 302
    round_.refresh_from_db()
    assert round_.is_open

    OrderRound.objects.filter(pk=round_.pk).update(closes_at=timezone.now() - timedelta(days=1))
    form = head.get(edit_url).context["reopen_form"]
    assert form.fields["closes_at"].required and form["closes_at"].value() is None
    page = head.post(reopen_url, {"closes_at": ""}, follow=True).content.decode()
    assert "Setze eine neue Frist in der Zukunft." in page
    round_.refresh_from_db()
    assert not round_.is_open


def test_order_form_counts_up_to_highest_row_index(client_for, turnen, shirt, round_, child):
    """Fehlende Zeilen dazwischen (z. B. leere Felder nicht übertragen) verschlucken keine späteren."""
    medium = str(shirt.variants.first().pk)
    data = {f"p{shirt.pk}-4-variant": medium, f"p{shirt.pk}-4-quantity": "2"}
    response = client_for("parent").post(reverse("shop_round_order", args=[round_.pk, child.pk]), data)
    assert response.status_code == 302
    assert Order.objects.get().lines.get().quantity == 2


def test_order_form_hides_products_of_an_ordered_partner(client_for, users, turnen, shirt, child):
    cap = product(turnen, name="Kappe", partner="Textildruck Muster")
    round_ = order_round(turnen, shirt, cap)
    other = order_with_line(shirt, users["trainer"].person)
    other.round = round_
    other.save()
    Shipment.objects.create(order=other, partner=shirt.partner, ordered_at=timezone.now())
    url = reverse("shop_round_order", args=[round_.pk, child.pk])
    parent = client_for("parent")
    response = parent.get(url)
    assert [block["product"] for block in response.context["form"].blocks] == [cap]
    assert "Bei Sporthaus Beispiel ist schon beim Partner-Shop bestellt" in response.content.decode()
    # Schon in der eigenen Bestellung: bleibt im Formular (verringern geht).
    mine = order_with_line(shirt, child)
    mine.round = round_
    mine.save()
    mine.lines.update(variant=shirt.variants.first(), variant_name="M")
    Shipment.objects.create(order=mine, partner=shirt.partner)
    blocks = parent.get(url).context["form"].blocks
    assert {block["product"] for block in blocks} == {shirt, cap}


def test_my_orders_paginated(client_for, turnen, child):
    """„Meine Bestellungen“: 50 je Seite, neueste zuerst, feste Zahl Abfragen je Seite."""
    client = client_for("parent")
    url = reverse("my_orders")
    item = product(turnen)
    first_order = order_with_line(item, child)
    client.get(url)
    small, _ = _queries(client, url)
    orders = [first_order] + [order_with_line(item, child) for _ in range(119)]
    large, html = _queries(client, url)
    assert large == small, (small, large)
    links = [f'href="{reverse("my_order", args=[order.pk])}"' for order in orders]
    assert [link for link in links if link in html] == links[-50:]
    assert html.index(links[-1]) < html.index(links[-2])
    assert "120 Bestellungen" in html and "Seite 1 von 3" in html
    third, html = _queries(client, url + "?seite=3")
    assert third == small
    assert [link for link in links if link in html] == links[:20]
    # Der Filter je Person bleibt beim Blättern erhalten
    html = client.get(url, {"person": child.pk, "seite": 2}).content.decode()
    assert f"person={child.pk}&amp;seite=3" in html or f"seite=3&amp;person={child.pk}" in html
