"""Excel-Export einer Runde und der offenen Einzelbestellungen."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from portal.core.models import AuditEntry
from portal.shop import export, services

from .factories import make_order, order_round, product

pytestmark = pytest.mark.django_db


def rows(content, sheet):
    return [list(row) for row in load_workbook(BytesIO(content))[sheet].iter_rows(values_only=True)]


def test_round_xlsx_sheets_and_sums(users, child, turnen):
    head = users["turnen_head"]
    shirt = product(turnen, name="Shirt", price="10.00", partner="Sporthaus Beispiel")
    cap = product(turnen, name="Kappe", price="8.00", partner="Textil: Muster/Nord")
    round_ = order_round(turnen, shirt, cap)
    first = make_order(shirt, child, round_, quantity=2)
    first.lines.update(variant_name="M", note="=Kim")
    second = make_order(shirt, users["trainer"].person, round_, quantity=3)
    second.lines.update(variant_name="M")
    make_order(cap, users["turnen_admin"].person, round_)
    gone = make_order(shirt, users["turnen_head"].person, round_, quantity=7)
    services.cancel_order(gone, by=head)

    content = export.round_xlsx(round_)
    book = load_workbook(BytesIO(content))
    assert book.sheetnames == ["Sporthaus Beispiel", "Textil Muster Nord", "Bestellungen"]
    sheet = rows(content, "Sporthaus Beispiel")
    assert sheet[0] == ["Produkt", "Variante", "Anzahl", "Freitext", "Summe je Variante"]
    assert sorted(sheet[1:], key=str) == sorted([["Shirt", "M", 3, None, 5], ["Shirt", "M", 2, "=Kim", None]], key=str)
    assert book["Sporthaus Beispiel"]["D3"].data_type == "s"
    orders = rows(content, "Bestellungen")
    assert orders[0][:2] == ["Nummer", "Person"] and len(orders) == 5
    by_number = {row[0]: row for row in orders[1:]}
    assert "storniert" in by_number[gone.number]
    assert 20 in by_number[first.number]


def test_single_orders_xlsx_has_address(users, child, turnen, athletics):
    head = users["turnen_head"]
    shirt = product(turnen, name="Shirt", price="10.00", single_order_allowed=True)
    open_ = make_order(shirt, child)
    open_.address = {"street": "Weg 1", "postal_code": "01234", "city": "Musterstadt", "country": "Deutschland"}
    open_.save()
    gone = make_order(shirt, users["trainer"].person)
    services.cancel_order(gone, by=head)
    done = make_order(shirt, users["turnen_admin"].person)
    services.confirm(done, total=Decimal("0"), payment_info="Text", by=head)
    services.set_ordered(done.shipments.get(), True, by=head)
    services.set_delivered(done.shipments.get(), True, by=head)
    make_order(product(athletics, name="Fremd"), users["athletics_member"].person)

    found = rows(export.single_orders_xlsx(turnen), "Einzelbestellungen")
    assert [row[0] for row in found[1:]] == [open_.number]
    assert {"Weg 1", "01234", "Musterstadt", "1 × Shirt"} <= set(found[1])


def test_exports_are_logged_and_protected(users, client_for, turnen):
    shirt = product(turnen)
    round_ = order_round(turnen, shirt)
    urls = [
        reverse("shop_round_export", args=[turnen.pk, round_.pk]),
        reverse("shop_single_export", args=[turnen.pk]),
    ]
    for url in urls:
        assert client_for("trainer").get(url).status_code == 404
        response = client_for("turnen_head").get(url)
        assert response.status_code == 200 and response["Content-Type"] == export.CONTENT_TYPE
        assert "attachment" in response["Content-Disposition"]
    assert AuditEntry.objects.filter(action="export", area="shop").count() == 2


def test_sheet_title_never_ends_in_apostrophe():
    used: set[str] = set()
    name = "A" * 30 + "'B"
    first, second = export._sheet_title(name, used), export._sheet_title(name, used)
    assert first == "A" * 30 and second == "A" * 29 + " 2"
    for title in (export._sheet_title("B" * 28 + "'CDEF", used), export._sheet_title("B" * 28 + "'CDEF", used)):
        assert len(title) <= 31 and not title.startswith("'") and not title.endswith("'")
    assert export._sheet_title("'", used) == "Partner-Shop"
