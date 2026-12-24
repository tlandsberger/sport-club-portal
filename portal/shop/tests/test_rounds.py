"""Bestellrunden: anlegen, ändern, schließen (auch durch den Job), wieder öffnen."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from portal.core import scheduler
from portal.core.models import AuditEntry
from portal.shop import catalog
from portal.shop.models import OrderRound, Shipment

from .factories import order_round, order_with_line, product

pytestmark = pytest.mark.django_db


def later(days=7):
    return timezone.now() + timedelta(days=days)


def audit_actions():
    return list(AuditEntry.objects.filter(area="shop").order_by("pk").values_list("action", flat=True))


def test_save_round(users, turnen):
    a, b = product(turnen, name="A"), product(turnen, name="B")
    round_ = catalog.save_round(
        OrderRound(department=turnen, name="Winter", closes_at=later()), [a.pk, b.pk], by=users["turnen_head"]
    )
    assert set(round_.products.all()) == {a, b} and round_.is_open
    round_.name = "Frühling"
    catalog.save_round(round_, [a.pk], by=users["turnen_head"])
    assert list(round_.products.all()) == [a]
    assert audit_actions() == ["round_add", "round_change"]
    changes = AuditEntry.objects.get(area="shop", action="round_change").changes
    assert changes["Name"] == ["Winter", "Frühling"]


def test_save_round_checks(users, turnen, athletics):
    own, foreign = product(turnen), product(athletics, name="Spikes")
    inactive = product(turnen, name="Alt", is_active=False)
    by = users["turnen_head"]
    for name, closes_at, ids, message in [
        ("", later(), [own.pk], "Namen"),
        ("W", later(-1), [own.pk], "Zukunft"),
        ("W", later(), [], "mindestens ein Produkt"),
        ("W", later(), [foreign.pk], "nicht zu diesem Shop"),
        ("W", later(), [inactive.pk], "nicht zu diesem Shop"),
    ]:
        with pytest.raises(ValidationError, match=message):
            catalog.save_round(OrderRound(department=turnen, name=name, closes_at=closes_at), ids, by=by)
    assert not OrderRound.objects.exists()


def test_closed_round_only_name_changes(users, turnen):
    a, b = product(turnen, name="A"), product(turnen, name="B")
    round_ = order_round(turnen, a, days=-1)
    by = users["turnen_head"]
    round_.closes_at = later()
    with pytest.raises(ValidationError, match="geschlossen"):
        catalog.save_round(round_, [a.pk], by=by)
    round_.refresh_from_db()
    with pytest.raises(ValidationError, match="geschlossen"):
        catalog.save_round(round_, [a.pk, b.pk], by=by)
    round_.name = "Neu"
    catalog.save_round(round_, [a.pk], by=by)
    round_.refresh_from_db()
    assert round_.name == "Neu" and not round_.is_open


def test_close_round(users, turnen):
    round_ = order_round(turnen, product(turnen))
    catalog.close_round(round_, by=users["turnen_head"])
    catalog.close_round(round_, by=users["turnen_head"])
    round_.refresh_from_db()
    assert round_.closed_at and not round_.is_open and audit_actions() == ["round_close"]


def test_close_due_rounds_job(users, turnen):
    due = order_round(turnen, days=-1)
    open_ = order_round(turnen, name="Offen")
    assert catalog.close_due_rounds() == 1
    assert catalog.close_due_rounds() == 0
    due.refresh_from_db()
    open_.refresh_from_db()
    assert due.closed_at and open_.closed_at is None
    entry = AuditEntry.objects.get(area="shop", action="round_close")
    assert entry.actor is None
    assert catalog.close_due_rounds_job in scheduler._periodic


def test_reopen_only_before_ordered(users, turnen, child):
    item = product(turnen)
    round_ = order_round(turnen, item, days=-1)
    catalog.close_due_rounds()
    by = users["turnen_head"]
    with pytest.raises(ValidationError, match="neue Frist"):
        catalog.reopen_round(round_, by=by)
    catalog.reopen_round(round_, by=by, closes_at=later())
    round_.refresh_from_db()
    assert round_.is_open and audit_actions()[-1] == "round_reopen"

    catalog.close_round(round_, by=by)
    catalog.reopen_round(round_, by=by)  # Frist liegt noch in der Zukunft
    catalog.close_round(round_, by=by)
    order = order_with_line(item, child)
    order.round = round_
    order.save()
    Shipment.objects.create(order=order, partner=item.partner, ordered_at=timezone.now())
    with pytest.raises(ValidationError, match="beim Partner-Shop bestellt"):
        catalog.reopen_round(round_, by=by, closes_at=later())
    round_.refresh_from_db()
    assert not round_.is_open
