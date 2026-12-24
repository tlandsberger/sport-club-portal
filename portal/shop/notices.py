"""Benachrichtigungen im Shop: Push-Benachrichtigung, sonst Mail (``notifications.services``). Die Services rufen die
Funktionen in ihrer Transaktion auf; verschickt wird nach dem Commit. Wer selbst gehandelt hat, bekommt nichts.

Schlüssel: ``shop:<anlass>:<bestellung>``, bei Liefer-Ständen ``…:<liefer-stand>`` (je Stand nur einmal); Anlässe, die
sich wiederholen können, tragen dazu den Zeitpunkt. Neue Bestellrunde: ``shop:round:<runde>:<benutzer>``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from portal.club import branding
from portal.notifications import services as notifications
from portal.people.services import recipients_of

from . import rights
from .models import Order, OrderRound, Shipment

KIND = "shop"


def _euro(amount: Decimal) -> str:
    return f"{amount:.2f} €".replace(".", ",")


def _order(order: Order) -> str:
    return f"Bestellung {order.number} für {order.person}"


def _send(order: Order, key: str, title: str, body: str, by: Any) -> None:
    """Nach dem Commit an die Person bzw. ihre Vertreter."""
    person, department = order.person, order.department
    url = reverse("my_order", args=[order.pk])

    def send() -> None:
        notifications.notify_person(person, key, title, body, url, department=department, kind=KIND, exclude=by)

    transaction.on_commit(send)


def _once_key(occasion: str, order: Order) -> str:
    """Schlüssel für Anlässe, die sich wiederholen können."""
    return f"shop:{occasion}:{order.pk}:{timezone.now().timestamp()}"


def amount_confirmed(order: Order, *, first: bool, old_total: Decimal | None, by: Any) -> None:
    """Betrag bestätigt bzw. danach Betrag oder Zahlungsinformationen geändert."""
    total = order.confirmed_total or Decimal("0")
    if first or old_total is None:
        occasion, title, amount = "confirmed", "Betrag bestätigt", f"Betrag {_euro(total)}."
    elif old_total != total:
        occasion, title, amount = "changed", "Betrag geändert", f"Betrag {_euro(old_total)} → {_euro(total)}."
    else:
        occasion, title, amount = "changed", "Zahlungsinformationen geändert", f"Betrag {_euro(total)}."
    body = f"{_order(order)}: {amount}\n\nZahlungsinformationen:\n{order.payment_info}"
    _send(order, _once_key(occasion, order), title, body, by)


def lines_changed(order: Order, *, old_lines: str, new_lines: str, old_total: Decimal, by: Any) -> None:
    body = (
        f"{_order(order)}: Die Leitung hat die Positionen geändert.\n\nVorher: {old_lines}\nNachher: {new_lines}\n"
        f"Vorläufiger Betrag {_euro(old_total)} → {_euro(order.estimated_total)}."
    )
    if order.confirmed_at:
        body += " Den neuen Betrag bestätigt die Leitung."
    _send(order, _once_key("changed", order), "Bestellung geändert", body, by)


def created(order: Order, *, lines: str, by: Any) -> None:
    body = f"Die Leitung hat die {_order(order)} angelegt: {lines}. Vorläufiger Betrag {_euro(order.estimated_total)}."
    _send(order, _once_key("created", order), "Bestellung angelegt", body, by)


def cancelled(order: Order, *, by: Any) -> None:
    body = f"{_order(order)} wurde von der Leitung storniert."
    _send(order, _once_key("cancelled", order), "Bestellung storniert", body, by)


def delivered(shipment: Shipment, *, by: Any) -> None:
    """„geliefert“ (Sammelbestellung: liegt zur Ausgabe bereit) bzw. „verschickt“, je Partner-Shop."""
    order = shipment.order
    if order.round_id is None:
        occasion, title, state = "shipped", "Bestellung verschickt", "wurde verschickt"
    else:
        occasion, title, state = "delivered", "Bestellung geliefert", "liegt zur Ausgabe bereit"
    body = f"{_order(order)} von {shipment.partner} {state}."
    _send(order, f"shop:{occasion}:{order.pk}:{shipment.pk}", title, body, by)


def round_opened(round_: OrderRound, *, by: Any) -> None:
    """Neue Bestellrunde an alle, die dort bestellen dürfen (je Benutzer einmal)."""
    department, name, pk = round_.department, round_.name, round_.pk
    owner = "des Vereins" if department is None else f"der Abteilung {department.name}"
    deadline = timezone.localtime(round_.closes_at).strftime("%d.%m.%Y um %H:%M")
    body = f"Im Shop {owner} ist die Bestellrunde „{name}“ offen. Du kannst bis {deadline} Uhr bestellen."
    url = reverse("my_shop")
    skipped = getattr(by, "pk", None)

    def send() -> None:
        users = [user for user in recipients_of(rights.members(department)) if user.pk != skipped]
        if not users:
            return
        prefix = branding.effective(department).name
        for user in users:
            notifications.notify(
                user,
                key=f"shop:round:{pk}:{user.pk}",
                kind=KIND,
                title=f"Neue Bestellrunde: {name}",
                body=body,
                url=url,
                mail_prefix=prefix,
                department=department,
            )

    transaction.on_commit(send)
