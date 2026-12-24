"""Beträge in den Formularen: Text mit ``inputmode="decimal"``, deutsch formatiert, Komma und Punkt erlaubt."""

from __future__ import annotations

from decimal import Decimal

import pytest

from portal.shop.forms import ConfirmForm, ProductForm, VariantForm
from portal.shop.models import Product

from .factories import product

pytestmark = pytest.mark.django_db

PRODUCT = {"name": "Shirt", "partner": "Sporthaus Beispiel", "is_active": "on"}


@pytest.mark.parametrize("raw", ["77,00", "77.00", "77", "77,5"])
def test_amounts_accept_comma_and_point(raw):
    expected = Decimal(raw.replace(",", "."))
    form = ProductForm({**PRODUCT, "price": raw, "shipping_cost": raw}, instance=Product())
    assert form.is_valid(), form.errors
    assert form.cleaned_data["price"] == expected and form.cleaned_data["shipping_cost"] == expected
    variant = VariantForm({"name": "M", "price": raw})
    assert variant.is_valid(), variant.errors
    assert variant.cleaned_data["price"] == expected
    confirm = ConfirmForm({"total": raw, "payment_info": "Text"})
    assert confirm.is_valid(), confirm.errors
    assert confirm.cleaned_data["total"] == expected


@pytest.mark.parametrize("raw", ["-1", "-1,00", "1,234", "1.234,00", "abc"])
def test_amounts_still_validated(raw):
    assert not ProductForm({**PRODUCT, "price": raw}, instance=Product()).is_valid()
    assert not VariantForm({"name": "M", "price": raw}).is_valid()
    assert not ConfirmForm({"total": raw, "payment_info": "Text"}).is_valid()


def test_amounts_render_as_german_text(turnen):
    item = product(turnen, price="77.00", shipping_cost=Decimal("4.90"))
    html = str(ProductForm(instance=item))
    assert 'value="77,00"' in html and 'value="4,90"' in html
    assert 'type="number"' not in html
    assert 'inputmode="decimal"' in html
    confirm = str(ConfirmForm(initial={"total": Decimal("1234.50"), "payment_info": ""})["total"])
    assert 'value="1234,50"' in confirm and 'type="text"' in confirm and 'inputmode="decimal"' in confirm
    variant = str(VariantForm(initial={"name": "M", "price": Decimal("12.00")})["price"])
    assert 'value="12,00"' in variant and 'type="text"' in variant
