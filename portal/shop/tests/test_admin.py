"""Technische Verwaltung: Bestellungen und Nummernzähler nur ansehen; gelöscht wird nur mit der Person."""

from __future__ import annotations

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.shop import services
from portal.shop.models import Order, OrderLine, OrderNumber, Shipment

from .factories import make_order, product

pytestmark = pytest.mark.django_db


@pytest.fixture
def root(users, client):
    user = users["club_admin"]
    user.is_staff = user.is_superuser = True
    user.save()
    client.force_login(user)
    return client


def test_admin_cannot_change_or_delete_orders_but_person(turnen, child, root):
    order = make_order(product(turnen), child)
    counter = OrderNumber.objects.create(year=2026, last=5)
    for name, pk in (("order", order.pk), ("ordernumber", counter.pk)):
        change = reverse(f"admin:shop_{name}_change", args=[pk])
        assert root.get(change).status_code == 200
        assert root.post(change, {}).status_code == 403
        assert root.get(reverse(f"admin:shop_{name}_add")).status_code == 403
        assert root.post(reverse(f"admin:shop_{name}_delete", args=[pk]), {"post": "yes"}).status_code == 403
        root.post(
            reverse(f"admin:shop_{name}_changelist"),
            {"action": "delete_selected", "_selected_action": [pk], "post": "yes"},
        )
    assert Order.objects.exists() and OrderNumber.objects.get().last == 5
    child.delete()
    assert not (Order.objects.exists() or OrderLine.objects.exists() or Shipment.objects.exists())


def test_next_number_ignores_numbers_without_digits(turnen, child):
    year = timezone.localdate().year
    item = product(turnen)
    for number in (f"{year}-altnummer", f"{year}-", f"{year}-0007"):
        order = make_order(item, child)
        order.number = number
        order.save()
    assert services._next_number() == f"{year}-0008"
