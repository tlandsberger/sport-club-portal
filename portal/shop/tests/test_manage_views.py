"""Verwaltungsseiten der Bestellungen: Runde, Bestellung, Einzelbestellungen, Anlegen; Rechte und Abfragen."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.shop import catalog, services
from portal.shop.models import Order, ShopSettings

from .factories import make_order, order_round, product, variant

pytestmark = pytest.mark.django_db


@pytest.fixture
def shirt(turnen):
    return product(turnen, name="Shirt", price="10.00", single_order_allowed=True, note_label="Namensdruck")


@pytest.fixture
def round_(turnen, shirt):
    return order_round(turnen, shirt)


def page(client, name, *args):
    response = client.get(reverse(name, args=args))
    assert response.status_code == 200
    return response.content.decode()


def test_manage_views_rights(users, client_for, turnen, athletics, child, shirt, round_):
    order = make_order(shirt, child, round_)
    shipment = order.shipments.get()
    gets = [
        ("shop_round", [turnen.pk, round_.pk]),
        ("shop_order_manage", [turnen.pk, order.pk]),
        ("shop_order_create", [turnen.pk]),
    ]
    posts = [
        ("shop_round_confirm", [turnen.pk, round_.pk], {"payment_info": "x"}),
        ("shop_round_mark", [turnen.pk, round_.pk], {"partner": shirt.partner, "step": "ordered"}),
        ("shop_single_mark", [turnen.pk], {"partner": shirt.partner, "step": "ordered"}),
        ("shop_order_confirm", [turnen.pk, order.pk], {"total": "1", "payment_info": "x"}),
        ("shop_order_step", [turnen.pk, order.pk], {"step": "ordered", "value": "1", "shipment": shipment.pk}),
        ("shop_order_lines", [turnen.pk, order.pk], {}),
        ("shop_order_manage_cancel", [turnen.pk, order.pk], {"confirmed": "1"}),
    ]
    for name in ("trainer", "parent", "athletics_member"):
        client = client_for(name)
        for url_name, args in gets:
            assert client.get(reverse(url_name, args=args)).status_code == 404, (name, url_name)
        for url_name, args, data in posts:
            assert client.post(reverse(url_name, args=args), data).status_code == 404, (name, url_name)
    shipment.refresh_from_db()
    assert shipment.ordered_at is None and Order.objects.get().cancelled_at is None
    # fremde Abteilung: die Bestellung gibt es dort nicht
    club = client_for("club_admin")
    assert club.get(reverse("shop_order_manage", args=[athletics.pk, order.pk]), follow=True).status_code == 404
    assert client_for("turnen_head").get(reverse("shop_order_manage", args=[athletics.pk, order.pk])).status_code == 404
    admin = client_for("turnen_admin")
    for url_name, args in gets:
        assert admin.get(reverse(url_name, args=args)).status_code == 200, url_name
    for url_name, args, _ in posts:
        assert admin.get(reverse(url_name, args=args)).status_code == 405, url_name


def test_round_page_actions_by_state(users, client_for, turnen, child, shirt, round_):
    head = client_for("turnen_head")
    order = make_order(shirt, child, round_, quantity=2)
    html = page(head, "shop_round", turnen.pk, round_.pk)
    assert "Runde schließen" in html and "Beträge bestätigen" not in html
    assert order.number in html and reverse("shop_order_manage", args=[turnen.pk, order.pk]) in html
    assert f'href="{reverse("my_order", args=[order.pk])}"' not in html
    assert reverse("shop_round", args=[turnen.pk, round_.pk]) in page(head, "shop_rounds", turnen.pk)

    head.post(reverse("shop_round_close", args=[turnen.pk, round_.pk]))
    ShopSettings.objects.create(department=turnen, payment_info="Konto der Abteilung")
    html = page(head, "shop_round", turnen.pk, round_.pk)
    assert "Beträge bestätigen" in html and "Konto der Abteilung" in html

    response = head.post(reverse("shop_round_confirm", args=[turnen.pk, round_.pk]), {"payment_info": "Bar zahlen"})
    assert response.status_code == 302
    order.refresh_from_db()
    assert order.confirmed_total == Decimal("20.00") and order.payment_info == "Bar zahlen"
    assert "Beträge bestätigen" not in page(head, "shop_round", turnen.pk, round_.pk)

    mark = reverse("shop_round_mark", args=[turnen.pk, round_.pk])
    head.post(mark, {"partner": shirt.partner, "step": "ordered"})
    assert order.shipments.get().ordered_at


def test_confirm_prefills_settings_text(users, client_for, turnen, child, shirt):
    ShopSettings.objects.create(department=turnen, payment_info="Konto der Abteilung")
    order = make_order(shirt, child)
    head = client_for("turnen_head")
    response = head.get(reverse("shop_order_manage", args=[turnen.pk, order.pk]))
    form = response.context["confirm_form"]
    assert form["payment_info"].value() == "Konto der Abteilung" and form["total"].value() == Decimal("10.00")
    html = response.content.decode()
    assert reverse("shop_single_orders", args=[turnen.pk]) in html
    head.post(
        reverse("shop_order_confirm", args=[turnen.pk, order.pk]), {"total": "11.50", "payment_info": "Nur heute"}
    )
    order.refresh_from_db()
    assert order.confirmed_total == Decimal("11.50") and order.payment_info == "Nur heute"
    form = head.get(reverse("shop_order_manage", args=[turnen.pk, order.pk])).context["confirm_form"]
    assert form["payment_info"].value() == "Nur heute" and form["total"].value() == Decimal("11.50")
    bad = head.post(reverse("shop_order_confirm", args=[turnen.pk, order.pk]), {"total": "", "payment_info": ""})
    assert bad.status_code == 200 and bad.context["confirm_form"].errors


def test_open_round_order_shows_hint_instead_of_confirm(users, client_for, turnen, child, shirt, round_):
    order = make_order(shirt, child, round_)
    head = client_for("turnen_head")
    response = head.get(reverse("shop_order_manage", args=[turnen.pk, order.pk]))
    assert response.context["confirm_form"] is None
    html = response.content.decode()
    assert "sobald die Bestellrunde geschlossen ist" in html
    assert reverse("shop_round", args=[turnen.pk, round_.pk]) in html


def test_steps_lines_and_cancel_via_views(users, client_for, turnen, child, shirt):
    order = make_order(shirt, child)
    shipment = order.shipments.get()
    head = client_for("turnen_head")
    step_url = reverse("shop_order_step", args=[turnen.pk, order.pk])
    head.post(step_url, {"step": "ordered", "value": "1", "shipment": shipment.pk})
    shipment.refresh_from_db()
    assert shipment.ordered_at
    response = head.post(step_url, {"step": "paid", "value": "1"}, follow=True)
    assert "Bestätige zuerst den Betrag." in response.content.decode()
    other = make_order(shirt, users["trainer"].person).shipments.get()
    assert head.post(step_url, {"step": "ordered", "value": "1", "shipment": other.pk}).status_code == 404
    assert head.post(step_url, {"step": "nix", "value": "1"}).status_code == 404

    line = order.lines.get()
    lines_url = reverse("shop_order_lines", args=[turnen.pk, order.pk])
    # Schon bestellt: nicht erhöhen; ohne den Haken geht es.
    blocked = head.post(lines_url, {f"l{line.pk}-quantity": "3", f"l{line.pk}-note": "Kim"})
    assert "schon beim Partner-Shop bestellt" in blocked.content.decode()
    head.post(step_url, {"step": "ordered", "value": "0", "shipment": shipment.pk})
    head.post(lines_url, {f"l{line.pk}-quantity": "3", f"l{line.pk}-note": "Kim"})
    order.refresh_from_db()
    assert order.estimated_total == Decimal("30.00") and order.lines.get().note == "Kim"

    cancel_url = reverse("shop_order_manage_cancel", args=[turnen.pk, order.pk])
    assert "stornieren=1" in head.post(cancel_url)["Location"]
    head.post(cancel_url, {"confirmed": "1"})
    order.refresh_from_db()
    assert order.cancelled_at


def test_member_page_shows_previous_amount_and_difference(users, client_for, child, shirt):
    order = make_order(shirt, child)
    head = users["turnen_head"]
    services.confirm(order, total=Decimal("10"), payment_info="x", by=head)
    services.set_paid(order, True, by=head)
    services.confirm(order, total=Decimal("14"), payment_info="x", by=head)
    html = page(client_for("parent"), "my_order", order.pk)
    assert "vorher 10,00 €" in html and "Differenz: +4,00 €" in html


def test_create_order_page(users, client_for, turnen, child, athletics_member, shirt):
    medium = variant(shirt, "M")
    round_ = order_round(turnen, shirt, days=-1)
    catalog.close_round(round_, by=users["turnen_head"])
    head = client_for("turnen_head")
    url = reverse("shop_order_create", args=[turnen.pk]) + f"?runde={round_.pk}"
    html = head.get(url).content.decode()
    assert child.display_name in html and athletics_member.display_name not in html
    assert head.get(f"{url}&person={athletics_member.pk}").status_code == 404
    data = {f"p{shirt.pk}-0-variant": str(medium.pk), f"p{shirt.pk}-0-quantity": "1", f"p{shirt.pk}-0-note": ""}
    response = head.post(f"{url}&person={child.pk}", data)
    order = Order.objects.get()
    assert response["Location"] == reverse("shop_order_manage", args=[turnen.pk, order.pk])
    assert order.created_by == users["turnen_head"]


def _queries(client, url):
    with CaptureQueriesContext(connection) as context:
        assert client.get(url).status_code == 200
    return len(context)


@pytest.mark.parametrize("single", [False, True])
def test_order_lists_have_fixed_query_count(users, client_for, turnen, child, shirt, round_, single):
    target = None if single else round_
    head = client_for("turnen_head")
    url = (
        reverse("shop_single_orders", args=[turnen.pk])
        if single
        else reverse("shop_round", args=[turnen.pk, round_.pk])
    )
    make_order(shirt, child, target)
    head.get(url)
    small = _queries(head, url)
    for name in ("turnen_head", "turnen_admin", "trainer"):
        make_order(shirt, users[name].person, target)
    make_order(product(turnen, name="Kappe", partner="Textildruck Muster"), child)
    assert _queries(head, url) == small


def test_club_area_keeps_department_when_creating(users, client_for, turnen, child, shirt):
    """Im Bereich „Verein“ mit Filter ``abteilung``: Link und Personenwahl behalten die Abteilung."""
    round_ = order_round(turnen, shirt, days=-1)
    head = client_for("club_head")
    create = reverse("shop_order_create", args=["verein"])
    html = head.get(reverse("shop_round", args=["verein", round_.pk]) + f"?abteilung={turnen.pk}").content.decode()
    link = f"{create}?abteilung={turnen.pk}&amp;runde={round_.pk}"
    assert f'href="{link}"' in html
    response = head.get(f"{create}?abteilung={turnen.pk}&runde={round_.pk}")
    assert response.status_code == 200
    assert f'<input type="hidden" name="abteilung" value="{turnen.pk}">' in response.content.decode()
    data = {f"p{shirt.pk}-0-quantity": "1", f"p{shirt.pk}-0-note": ""}
    response = head.post(f"{create}?abteilung={turnen.pk}&runde={round_.pk}&person={child.pk}", data)
    order = Order.objects.get()
    detail = reverse("shop_order_manage", args=["verein", order.pk])
    assert response["Location"] == f"{detail}?abteilung={turnen.pk}"
    # Ohne Filter (Bereich Abteilung) kein zusätzliches Feld
    own = client_for("turnen_head").get(reverse("shop_order_create", args=[turnen.pk]))
    assert 'name="abteilung"' not in own.content.decode()


def test_lines_after_cancel_redirects_with_message(users, client_for, turnen, child, shirt):
    order = make_order(shirt, child)
    line = order.lines.get()
    services.cancel_order(order, by=users["turnen_head"])
    url = reverse("shop_order_lines", args=[turnen.pk, order.pk])
    response = client_for("turnen_head").post(url, {f"l{line.pk}-quantity": "3"}, follow=True)
    assert response.redirect_chain == [(reverse("shop_order_manage", args=[turnen.pk, order.pk]), 302)]
    assert "Die Bestellung ist storniert." in [str(message) for message in response.context["messages"]]


def test_round_head_counts_cancelled_separately(users, client_for, turnen, child, shirt, round_):
    make_order(shirt, child, round_)
    gone = make_order(shirt, users["trainer"].person, round_)
    services.cancel_order(gone, by=users["turnen_head"])
    html = page(client_for("turnen_head"), "shop_round", turnen.pk, round_.pk)
    assert "· 1 Bestellung · 1 storniert" in html


def test_new_line_note_only_for_products_with_label(users, client_for, turnen, child, shirt):
    plain = product(turnen, name="Kappe", single_order_allowed=True)
    order = make_order(plain, child)
    head = client_for("turnen_head")
    url = reverse("shop_order_manage", args=[turnen.pk, order.pk])
    form = head.get(url).context["lines_form"]
    assert form.fields["n0-note"].label == "Freitext (nur Shirt)"
    response = head.post(
        reverse("shop_order_lines", args=[turnen.pk, order.pk]),
        {
            f"l{order.lines.get().pk}-quantity": "1",
            "n0-item": f"p{plain.pk}",
            "n0-quantity": "1",
            "n0-note": "Kim",
        },
    )
    assert "„Kappe“ hat keinen Freitext." in response.context["lines_form"].errors["n0-note"]
    shirt.note_label = ""
    shirt.save()
    assert "n0-note" not in head.get(url).context["lines_form"].fields


def test_confirmed_order_in_reopened_round(users, client_for, turnen, child, shirt, round_):
    order = make_order(shirt, child, round_)
    head = users["turnen_head"]
    catalog.close_round(round_, by=head)
    services.confirm(order, total=Decimal("12"), payment_info="x", by=head)
    catalog.reopen_round(round_, by=head)
    html = page(client_for("turnen_head"), "shop_order_manage", turnen.pk, order.pk)
    assert "Bestätigt sind 12,00 €." in html and "Die Bestellrunde ist wieder offen." in html
    assert "Den Betrag bestätigst du, sobald" not in html


def _done_orders(shirt, person, count):
    """``count`` stornierte Einzelbestellungen, nacheinander angelegt (Nummern aufsteigend)."""
    orders = [make_order(shirt, person) for _ in range(count)]
    Order.objects.filter(pk__in=[order.pk for order in orders]).update(cancelled_at=timezone.now())
    return orders


def test_done_single_orders_paginated(users, client_for, turnen, child, shirt):
    """„Abgeschlossen und storniert“: 50 je Seite, neueste zuerst, mit Blätterleiste; offene stehen auf jeder Seite."""
    head = client_for("turnen_head")
    url = reverse("shop_single_orders", args=[turnen.pk])
    open_order = make_order(shirt, child)
    done = _done_orders(shirt, child, 120)
    first = head.get(url).content.decode()
    links = [reverse("shop_order_manage", args=[turnen.pk, order.pk]) for order in done]
    shown = [link for link in links if f'href="{link}"' in first]
    assert len(shown) == 50 and shown == links[-50:]
    assert first.index(links[-1]) < first.index(links[-2])  # neueste zuerst
    assert "Seite 1 von 3" in first and 'rel="next"' in first and "120 Bestellungen" in first
    assert reverse("shop_order_manage", args=[turnen.pk, open_order.pk]) in first
    last = head.get(url, {"seite": 3}).content.decode()
    assert [link for link in links if f'href="{link}"' in last] == links[:20]
    assert "Seite 3 von 3" in last and 'rel="prev"' in last
    assert reverse("shop_order_manage", args=[turnen.pk, open_order.pk]) in last
    assert head.get(url, {"seite": "x"}).status_code == 200


def test_done_single_orders_fixed_query_count(users, client_for, turnen, child, shirt):
    head = client_for("turnen_head")
    url = reverse("shop_single_orders", args=[turnen.pk])
    make_order(shirt, child)
    _done_orders(shirt, child, 1)
    head.get(url)
    small = _queries(head, url)
    _done_orders(shirt, child, 119)
    assert _queries(head, url) == small
    assert _queries(head, url + "?seite=3") == small


def test_open_and_done_split_like_is_closed(users, client_for, turnen, child, shirt):
    """Die Abfrage ``open_orders_q`` trennt wie ``services.is_closed``: bezahlt und verschickt ist abgeschlossen."""
    head = client_for("turnen_head")
    paid = make_order(shirt, child)
    paid.confirmed_at = paid.paid_at = timezone.now()
    paid.save()
    shipped = make_order(shirt, child)
    shipped.confirmed_at = shipped.paid_at = timezone.now()
    shipped.save()
    shipped.shipments.update(ordered_at=timezone.now(), delivered_at=timezone.now())
    assert not services.is_closed(paid) and services.is_closed(Order.objects.get(pk=shipped.pk))
    html = page(head, "shop_single_orders", turnen.pk)
    done = html.index('id="h-fertig"')
    assert html.index(reverse("shop_order_manage", args=[turnen.pk, paid.pk])) < done
    assert html.index(reverse("shop_order_manage", args=[turnen.pk, shipped.pk])) > done
