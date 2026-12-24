"""Bausteine für die Tests des Shops."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from portal.shop.models import Order, OrderLine, OrderRound, Product, Shipment, Variant


def product(department=None, name="Trainingsanzug", price="40.00", **fields) -> Product:
    fields.setdefault("partner", "Sporthaus Beispiel")
    return Product.objects.create(department=department, name=name, price=Decimal(price), **fields)


def variant(product_: Product, name="M", price=None, position=0) -> Variant:
    return Variant.objects.create(
        product=product_, name=name, price=None if price is None else Decimal(price), position=position
    )


_numbers = iter(range(1, 100000))


def order_with_line(product_: Product, person, quantity=1) -> Order:
    order = Order.objects.create(
        department=product_.department,
        person=person,
        number=f"2026-{next(_numbers):04d}",
        estimated_total=product_.price * quantity,
    )
    OrderLine.objects.create(
        order=order,
        product=product_,
        product_name=product_.name,
        partner=product_.partner,
        quantity=quantity,
        unit_price=product_.price,
    )
    return order


def order_round(department=None, *products, name="Winter", days=7, **fields) -> OrderRound:
    fields.setdefault("closes_at", timezone.now() + timedelta(days=days))
    item = OrderRound.objects.create(department=department, name=name, **fields)
    item.products.set(products)
    return item


def make_order(product_: Product, person, round_: OrderRound | None = None, quantity=1) -> Order:
    """Bestellung mit einer Position und dem Liefer-Stand des Partner-Shops, ggf. in einer Runde."""
    order = order_with_line(product_, person, quantity)
    if round_ is not None:
        order.round = round_
        order.save(update_fields=["round"])
    Shipment.objects.create(order=order, partner=product_.partner)
    return order
