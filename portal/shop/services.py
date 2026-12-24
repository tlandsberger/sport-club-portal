"""Bestellen, Stornieren, Bestätigen, Haken und Stand einer Bestellung. Jede Änderung landet im Änderungsprotokoll
(``Area.SHOP``). Die Funktionen der Leitung prüfen ``rights.can_manage_order`` bzw. ``can_manage_orders`` (Anlegen:
``can_manage_shop``) selbst und melden, was sich geändert hat.

Eine Rundenbestellung gibt es je Person und Runde nur einmal (Constraint ``shop_one_order_per_round``): erneutes
Bestellen ersetzt ihre Positionen, solange die Runde offen ist und weder der Betrag bestätigt noch beim Partner-Shop
bestellt ist; eine stornierte Bestellung wird dabei wieder aufgenommen. Jede Einzelbestellung ist ein neuer Vorgang.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from decimal import Decimal
from typing import Any, Literal, NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models.functions import Length
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.people.models import Person

from . import notices, rights
from .models import Order, OrderLine, OrderNumber, OrderRound, Product, Shipment, Variant

NOTICE = (
    "Preise und Versandkosten können sich ändern. Den endgültigen Betrag bestätigt die Leitung nach der Bestellung."
)
ROUND_CLOSED = "Die Bestellrunde ist geschlossen."
ADDRESS_FIELDS = ("street", "postal_code", "city", "country")
ADDRESS_REQUIRED = ("street", "postal_code", "city")
MAX_TOTAL = Decimal("999999.99")
NOTE_LENGTH = 200


class LineInput(NamedTuple):
    """Eine gewünschte Position: Variante bzw. Produkt ohne Varianten, Anzahl, Freitext."""

    variant_or_product: Variant | Product
    quantity: int
    note: str = ""


class KeptLine(NamedTuple):
    """Eine vorhandene Position beim Ändern durch die Leitung; Anzahl 0 entfernt sie."""

    line: OrderLine
    quantity: int
    note: str = ""


class Change(NamedTuple):
    """Was sich an einer Bestellung geändert hat: Betrag vorher → nachher, Positionen als Text."""

    order: Order
    changed: bool
    first: bool = False
    old_total: Decimal | None = None
    new_total: Decimal | None = None
    old_lines: str = ""
    new_lines: str = ""


class Step(NamedTuple):
    """Ein Haken: ``name`` (``paid``, ``ordered``, ``delivered``, ``handed_out``), Zeitpunkt und ob er sich jetzt
    setzen bzw. zurücknehmen lässt."""

    name: str
    label: str
    done_at: Any
    enabled: bool
    shipment: Shipment | None = None


def has_address(person: Person) -> bool:
    return all(getattr(person, name).strip() for name in ADDRESS_REQUIRED)


def _ordered(order: Order) -> bool:
    return any(shipment.ordered_at for shipment in order.shipments.all())


def can_change(order: Order) -> bool:
    """Ob Mitglied bzw. Vertreter die Positionen noch ändern dürfen (die Frist der Runde prüft ``place_order``)."""
    return order.confirmed_at is None and order.paid_at is None and not _ordered(order)


def _delivery_done(order: Order) -> bool:
    field = "handed_out_at" if order.round_id else "delivered_at"
    return all(getattr(shipment, field) for shipment in order.shipments.all())


def is_closed(order: Order) -> bool:
    """Abgeschlossen: storniert, oder bezahlt und alles ausgegeben (Sammel) bzw. verschickt (Einzel)."""
    return order.cancelled_at is not None or (order.paid_at is not None and _delivery_done(order))


def status(order: Order) -> str:
    """Stand in einem Wort."""
    if order.cancelled_at:
        return "storniert"
    if order.confirmed_at is None:
        return "vorläufig"
    if order.paid_at is None:
        return "zu bezahlen"
    if _delivery_done(order):
        return "ausgegeben" if order.round_id else "verschickt"
    return "bezahlt"


def can_cancel(order: Order, user: Any) -> bool:
    """Leitung: solange nicht abgeschlossen. Mitglied bzw. Vertreter: bis der Betrag bestätigt oder beim Partner-Shop
    bestellt ist."""
    if is_closed(order):
        return False
    if rights.can_manage_order(user, order):
        return True
    return order.person_id in rights.own_person_ids(user) and order.confirmed_at is None and not _ordered(order)


@transaction.atomic
def cancel_order(order: Order, *, by: Any) -> None:
    current = Order.objects.select_related("department").get(pk=order.pk)
    if not rights.can_manage_order(by, current) and current.person_id not in rights.own_person_ids(by):
        raise PermissionDenied
    if current.cancelled_at:
        return
    if not can_cancel(current, by):
        raise ValidationError("Die Bestellung lässt sich nicht mehr stornieren. Wende dich an die Leitung.")
    current.cancelled_at = order.cancelled_at = timezone.now()
    current.cancelled_by = order.cancelled_by = by
    current.save(update_fields=["cancelled_at", "cancelled_by"])
    if rights.can_manage_order(by, current):
        notices.cancelled(current, by=by)
    audit.log(
        Area.SHOP,
        "order_cancel",
        f"Bestellung {current.number} storniert",
        actor=by,
        person_id=current.person_id,
    )


def _resolve(lines: Sequence[LineInput]) -> list[tuple[Product, Variant | None, int, str]]:
    """Positionen mit frisch geladenen Produkten und Varianten; prüft, was ohne Bestellart gilt."""
    if not lines:
        raise ValidationError("Wähle mindestens ein Produkt aus.")
    found = []
    for item, quantity, note in lines:
        variant = None
        if isinstance(item, Variant):
            variant = Variant.objects.filter(pk=item.pk).first()
            if variant is None:
                raise ValidationError("Eine Variante gibt es nicht mehr. Prüfe deine Bestellung.")
        product = Product.objects.select_related("department").get(pk=variant.product_id if variant else item.pk)
        note = note.strip()
        if not product.is_active:
            raise ValidationError(f"„{product.name}“ ist nicht mehr bestellbar.")
        if variant is None and product.variants.exists():
            raise ValidationError(f"Wähle eine Variante für „{product.name}“.")
        if quantity < 1:
            raise ValidationError("Die Anzahl muss mindestens 1 sein.")
        if note and not product.note_label:
            raise ValidationError(f"„{product.name}“ hat keinen Freitext.")
        if len(note) > NOTE_LENGTH:
            raise ValidationError(f"Der Freitext ist zu lang (höchstens {NOTE_LENGTH} Zeichen).")
        found.append((product, variant, quantity, note))
    return found


def _build_lines(entries: list[tuple[Product, Variant | None, int, str]], *, single: bool) -> list[OrderLine]:
    """Schnappschüsse; Versandkosten einmal je Produkt einer Einzelbestellung an dessen erster Position."""
    shipped: set[int] = set()
    lines = []
    for product, variant, quantity, note in entries:
        shipping = Decimal("0")
        if single and product.pk not in shipped:
            shipping = product.shipping_cost or Decimal("0")
            shipped.add(product.pk)
        price = variant.price if variant is not None and variant.price is not None else product.price
        lines.append(
            OrderLine(
                product=product,
                variant=variant,
                product_name=product.name,
                variant_name=variant.name if variant else "",
                partner=product.partner,
                quantity=quantity,
                unit_price=price,
                shipping_cost=shipping,
                note=note,
            )
        )
    return lines


def _total(lines: Sequence[OrderLine]) -> Decimal:
    return sum((line.unit_price * line.quantity + line.shipping_cost for line in lines), Decimal("0"))


def _text(lines: Sequence[OrderLine]) -> str:
    return ", ".join(f"{line.quantity} × {line}" + (f" („{line.note}“)" if line.note else "") for line in lines)


def _key(lines: Sequence[OrderLine]) -> list[tuple[Any, ...]]:
    """Alles, was eine Position ausmacht: gleiche Schlüssel heißen unveränderte Bestellung."""
    fields: list[str] = ["product_id", "variant_id", "product_name", "variant_name", "partner"]
    fields += ["quantity", "unit_price", "shipping_cost", "note"]
    return [tuple(getattr(line, name) for name in fields) for line in lines]


def _next_number() -> str:
    """``JJJJ-NNNN``, fortlaufend je Jahr. Der Zähler (``OrderNumber``) sorgt dafür, dass Nummern gelöschter
    Bestellungen nicht neu vergeben werden; höhere vorhandene Nummern (nach Länge sortiert, auch über 9999) zählen mit.
    Nur innerhalb der Transaktion der Bestellung aufrufen."""
    year = timezone.localdate().year
    prefix = f"{year}-"
    highest = (
        # Nur Nummern dieses Formats: Alles andere (z. B. von Hand geändert) zählt nicht mit.
        Order.objects.filter(number__regex=rf"^{prefix}[0-9]+$")
        .order_by(Length("number").desc(), "-number")
        .values_list("number", flat=True)
        .first()
    )
    counter, _ = OrderNumber.objects.select_for_update().get_or_create(year=year)
    counter.last = max(counter.last, int(highest.removeprefix(prefix)) if highest else 0) + 1
    counter.save(update_fields=["last"])
    return f"{prefix}{counter.last:04d}"


def _existing_order(round_: OrderRound, person: Person) -> Order | None:
    return Order.objects.filter(round=round_, person=person).first()


def ordered_partners(round_: OrderRound) -> set[str]:
    """Partner-Shops, für die in der Runde (bei irgendeiner Bestellung) „beim Partner-Shop bestellt“ gesetzt ist."""
    shipments = Shipment.objects.filter(order__round=round_, ordered_at__isnull=False)
    return set(shipments.values_list("partner", flat=True))


def ordered_text(partners: Iterable[str]) -> str:
    return f"Bei {', '.join(sorted(partners))} ist schon beim Partner-Shop bestellt."


def _check_nothing_added(
    round_: OrderRound, person: Person, entries: list[tuple[Product, Variant | None, int, str]]
) -> None:
    """Bei schon bestellten Partner-Shops kommt nichts mehr dazu: je Produkt und Variante höchstens so viel wie in der
    bestehenden, nicht stornierten Bestellung der Person."""
    closed = ordered_partners(round_)
    wanted: Counter[tuple[str, int, int | None]] = Counter()
    for product, variant, quantity, _ in entries:
        if product.partner in closed:
            wanted[product.partner, product.pk, variant.pk if variant else None] += quantity
    if not wanted:
        return
    order = _existing_order(round_, person)
    if order is not None and not can_change(order):
        return  # ``_store`` meldet, dass sich die Bestellung nicht mehr ändern lässt.
    if order is not None and order.cancelled_at is None:
        for line in order.lines.all():
            wanted[line.partner, line.product_id, line.variant_id] -= line.quantity
    if names := {partner for (partner, _, _), quantity in wanted.items() if quantity > 0}:
        raise ValidationError(ordered_text(names))


def _sync_shipments(order: Order, lines: Sequence[OrderLine]) -> list[str]:
    """Liefer-Stände passend zu den Partner-Shops der Positionen: entfallene löschen, neue offen anlegen. Liefert die
    entfallenen mit „beim Partner-Shop bestellt“ als Text fürs Protokoll (Partner-Shop und Datum)."""
    partners = {line.partner for line in lines}
    dropped = order.shipments.exclude(partner__in=partners)
    ordered = [
        f"{partner}: beim Partner-Shop bestellt am {timezone.localtime(moment):%d.%m.%Y}"
        for partner, moment in dropped.filter(ordered_at__isnull=False).values_list("partner", "ordered_at")
    ]
    dropped.delete()
    present = set(order.shipments.values_list("partner", flat=True))
    Shipment.objects.bulk_create(Shipment(order=order, partner=name) for name in sorted(partners - present))
    return ordered


def _dropped_changes(dropped: list[str]) -> dict[str, Any]:
    return {"Liefer-Stand entfallen": ["; ".join(dropped), None]} if dropped else {}


def _retry(action: Callable[[], Order]) -> Order:
    attempts = 3
    while True:
        attempts -= 1
        try:
            with transaction.atomic():
                return action()
        except IntegrityError:
            # Gleichzeitig angelegt (Person und Runde bzw. Nummer): neu lesen und wiederholen.
            if not attempts:
                raise


def _address(person: Person) -> dict[str, str]:
    if not has_address(person):
        raise ValidationError("Für eine Einzelbestellung braucht es eine vollständige Adresse.")
    return {name: getattr(person, name).strip() for name in ADDRESS_FIELDS}


def place_order(*, person: Person, lines: Sequence[LineInput], by: Any, round: OrderRound | None = None) -> Order:
    """Bestellung aufgeben: in der offenen Runde ``round`` (ersetzt eine vorhandene der Person) oder als neue
    Einzelbestellung an die Adresse der Person. ``PermissionDenied``, wenn ``by`` für die Person bei diesem Eigentümer
    nicht bestellen darf, sonst ``ValidationError``."""
    return _retry(lambda: _place(person, lines, by, round))


def _place(person: Person, lines: Sequence[LineInput], by: Any, round_: OrderRound | None) -> Order:
    person = Person.objects.get(pk=person.pk)
    if round_ is not None:
        round_ = OrderRound.objects.select_related("department").get(pk=round_.pk)
    entries = _resolve(lines)
    department = round_.department if round_ is not None else entries[0][0].department
    if person not in rights.orderable_persons(by, department):
        raise PermissionDenied
    if any(product.department != department for product, *_ in entries):
        raise ValidationError("Eine Bestellung gilt nur für Produkte von einem Anbieter.")
    address: dict[str, str] = {}
    if round_ is not None:
        if not round_.is_open:
            raise ValidationError(ROUND_CLOSED)
        offered = set(round_.products.values_list("pk", flat=True))
        for product, *_ in entries:
            if product.pk not in offered:
                raise ValidationError(f"„{product.name}“ ist nicht Teil der Bestellrunde.")
        _check_nothing_added(round_, person, entries)
    else:
        for product, *_ in entries:
            if not product.single_order_allowed:
                raise ValidationError(f"„{product.name}“ gibt es nur in einer Bestellrunde.")
        address = _address(person)
    return _store(person, department, round_, entries, address, by, by_manager=False)


def _store(
    person: Person,
    department: Department | None,
    round_: OrderRound | None,
    entries: list[tuple[Product, Variant | None, int, str]],
    address: dict[str, str],
    by: Any,
    *,
    by_manager: bool,
) -> Order:
    """Bestellung anlegen bzw. die der Person in der Runde ersetzen; die Leitung (``by_manager``) nimmt nur eine
    stornierte wieder auf."""
    new_lines = _build_lines(entries, single=round_ is None)
    total = _total(new_lines)
    if total > MAX_TOTAL:
        raise ValidationError("Der Betrag ist zu hoch.")

    order = _existing_order(round_, person) if round_ is not None else None
    old_lines: list[OrderLine] = []
    old_total = None
    if order is None:
        order = Order.objects.create(
            department=department,
            round=round_,
            person=person,
            created_by=by,
            number=_next_number(),
            estimated_total=total,
            address=address,
        )
        action, verb = "order_place", "aufgegeben"
    else:
        if by_manager:
            if order.cancelled_at is None:
                raise ValidationError(f"Für diese Runde gibt es schon eine Bestellung: {order.number}.")
            # Wieder aufgenommen: neu zu bestätigen; „bezahlt“ bleibt (das Geld ist da).
            order.confirmed_at, order.confirmed_total, order.previous_total = None, None, None
            order.payment_info = ""
        elif not can_change(order):
            raise ValidationError("Diese Bestellung lässt sich nicht mehr ändern. Wende dich an die Leitung.")
        old_lines, old_total = list(order.lines.all()), order.estimated_total
        if order.cancelled_at is None and _key(old_lines) == _key(new_lines):
            return order
        order.estimated_total = total
        order.cancelled_at = None
        order.cancelled_by = None
        fields = ["estimated_total", "cancelled_at", "cancelled_by"]
        order.save(update_fields=[*fields, "confirmed_at", "confirmed_total", "previous_total", "payment_info"])
        order.lines.all().delete()
        action, verb = "order_change", "geändert"
    for line in new_lines:
        line.order = order
    OrderLine.objects.bulk_create(new_lines)
    dropped = _sync_shipments(order, new_lines)
    audit.log(
        Area.SHOP,
        action,
        f"Bestellung {order.number} {verb}",
        actor=by,
        person_id=person.pk,
        changes={
            "Positionen": [_text(old_lines), _text(new_lines)],
            "Vorläufiger Betrag": [None if old_total is None else str(old_total), str(total)],
            **_dropped_changes(dropped),
        },
    )
    return order


# Leitung: Bestätigen


def _locked(order: Order) -> Order:
    return Order.objects.select_related("department", "round__department", "person").get(pk=order.pk)


def _require_manager(order: Order, user: Any) -> None:
    if not rights.can_manage_order(user, order):
        raise PermissionDenied


def can_confirm(order: Order) -> bool:
    """Einzelbestellung bzw. geschlossene Runde, nicht storniert."""
    return order.cancelled_at is None and (order.round is None or not order.round.is_open)


def _payment_info(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValidationError("Gib die Zahlungsinformationen an.")
    return text


def _confirm(order: Order, total: Decimal, payment_info: str, by: Any) -> Change:
    if order.cancelled_at:
        raise ValidationError("Die Bestellung ist storniert.")
    if not can_confirm(order):
        raise ValidationError("Der Betrag lässt sich erst bestätigen, wenn die Bestellrunde geschlossen ist.")
    total = total.quantize(Decimal("0.01"))
    if total < 0 or total > MAX_TOTAL:
        raise ValidationError("Der Betrag muss zwischen 0 und 999999,99 € liegen.")
    first = order.confirmed_at is None
    old_total, old_info = order.confirmed_total, order.payment_info
    if not first and old_total == total and old_info == payment_info:
        return Change(order, changed=False, old_total=old_total, new_total=total)
    now = timezone.now()
    if not first and old_total != total:
        order.previous_total = old_total
    order.confirmed_total, order.payment_info = total, payment_info
    order.confirmed_at = order.confirmed_at or now
    was_paid = order.paid_at is not None
    if total == 0 and not was_paid:
        order.paid_at, order.paid_total = now, total
    elif total > 0 and was_paid and order.paid_total == 0:
        # Nur durch 0 € als bezahlt geführt: Jetzt ist zu bezahlen.
        order.paid_at, order.paid_total = None, None
    order.save(
        update_fields=["confirmed_total", "previous_total", "payment_info", "confirmed_at", "paid_at", "paid_total"]
    )
    changes: dict[str, Any] = {"Betrag": [None if old_total is None else str(old_total), str(total)]}
    if old_info != payment_info:
        changes["Zahlungsinformationen"] = [old_info, payment_info]
    if was_paid and order.paid_at is None:
        changes["bezahlt"] = [True, False]
    audit.log(
        Area.SHOP,
        "order_confirm" if first else "order_confirm_change",
        f"Betrag der Bestellung {order.number} {'bestätigt' if first else 'geändert'}",
        actor=by,
        person_id=order.person_id,
        changes=changes,
    )
    notices.amount_confirmed(order, first=first, old_total=old_total, by=by)
    return Change(order, changed=True, first=first, old_total=old_total, new_total=total)


@transaction.atomic
def confirm(order: Order, *, total: Decimal, payment_info: str, by: Any) -> Change:
    """Betrag und Zahlungsinformationen bestätigen; erneut bestätigen ändert sie. 0 € gilt als bezahlt und ist wieder zu
    bezahlen, wenn der Betrag steigt. Nach einer Zahlung bleibt „bezahlt“ bei Änderungen stehen
    (``Order.difference``)."""
    current = _locked(order)
    _require_manager(current, by)
    return _confirm(current, total, _payment_info(payment_info), by)


@transaction.atomic
def confirm_all(round: OrderRound, *, payment_info: str, by: Any) -> int:
    """Alle unbestätigten, nicht stornierten Bestellungen der geschlossenen Runde mit dem vorläufigen Betrag
    bestätigen; Anzahl der bestätigten."""
    current = OrderRound.objects.select_related("department").get(pk=round.pk)
    if not rights.can_manage_orders(by, current.department):
        raise PermissionDenied
    if current.is_open:
        raise ValidationError("Die Beträge lassen sich erst bestätigen, wenn die Bestellrunde geschlossen ist.")
    text = _payment_info(payment_info)
    orders = current.orders.filter(confirmed_at__isnull=True, cancelled_at__isnull=True)
    count = 0
    for order in orders.select_related("department", "round", "person").order_by("pk"):
        _confirm(order, order.estimated_total, text, by)
        count += 1
    return count


# Haken

LATER = {"ordered": "delivered_at", "delivered": "handed_out_at", "handed_out": None}
EARLIER = {"ordered": None, "delivered": "ordered_at", "handed_out": "delivered_at"}


def step_label(name: str, *, single: bool) -> str:
    if name == "delivered" and single:
        return "verschickt"
    return {
        "paid": "bezahlt",
        "ordered": "beim Partner-Shop bestellt",
        "delivered": "geliefert",
        "handed_out": "ausgegeben",
    }[name]


def paid_step(order: Order) -> Step:
    enabled = order.paid_at is not None or (order.confirmed_at is not None and order.cancelled_at is None)
    return Step("paid", "bezahlt", order.paid_at, enabled)


def shipment_steps(order: Order, shipment: Shipment) -> list[Step]:
    """Haken eines Liefer-Stands (Tabelle der Spec): setzen nur mit dem früheren, zurücknehmen nur ohne späteren."""
    single = order.round_id is None
    names = ["ordered", "delivered"] if single else ["ordered", "delivered", "handed_out"]
    steps = []
    for name in names:
        done_at = getattr(shipment, f"{name}_at")
        later, earlier = LATER[name], EARLIER[name]
        if done_at is not None:
            enabled = later is None or getattr(shipment, later) is None
        else:
            enabled = order.cancelled_at is None and (earlier is None or getattr(shipment, earlier) is not None)
        steps.append(Step(name, step_label(name, single=single), done_at, enabled, shipment))
    return steps


@transaction.atomic
def set_paid(order: Order, value: bool, *, by: Any) -> bool:
    """„bezahlt“ setzen (nur nach Bestätigung) oder zurücknehmen; ``False``, wenn es schon so war."""
    current = _locked(order)
    _require_manager(current, by)
    if value == (current.paid_at is not None):
        return False
    if not paid_step(current).enabled:
        if current.cancelled_at:
            raise ValidationError("Die Bestellung ist storniert.")
        raise ValidationError("Bestätige zuerst den Betrag.")
    current.paid_at = timezone.now() if value else None
    current.paid_total = current.confirmed_total if value else None
    current.save(update_fields=["paid_at", "paid_total"])
    _log_step(current, "bezahlt", value, by)
    return True


def _log_step(order: Order, label: str, value: bool, by: Any, partner: str = "") -> None:
    where = f" ({partner})" if partner else ""
    audit.log(
        Area.SHOP,
        "order_step",
        f"Bestellung {order.number}{where}: „{label}“ {'gesetzt' if value else 'zurückgenommen'}",
        actor=by,
        person_id=order.person_id,
        changes={label: [not value, value]},
    )


def _set_step(shipment: Shipment, name: str, value: bool, by: Any) -> bool:
    current = Shipment.objects.select_related("order__department", "order__person").get(pk=shipment.pk)
    _require_manager(current.order, by)
    changed = _apply_step(current, name, value, by)
    setattr(shipment, f"{name}_at", getattr(current, f"{name}_at"))
    return changed


def _apply_step(current: Shipment, name: str, value: bool, by: Any) -> bool:
    """Haken eines frisch geladenen Liefer-Stands setzen bzw. zurücknehmen; die Rechte prüft der Aufrufer."""
    order = current.order
    if name == "handed_out" and order.round_id is None:
        raise ValidationError("„ausgegeben“ gibt es nur bei Sammelbestellungen.")
    step = next(step for step in shipment_steps(order, current) if step.name == name)
    if value == (step.done_at is not None):
        return False
    if not step.enabled:
        if not value:
            raise ValidationError(f"„{step.label}“ lässt sich nicht zurücknehmen: Ein späterer Haken ist gesetzt.")
        if order.cancelled_at:
            raise ValidationError("Die Bestellung ist storniert.")
        before = step_label(str(EARLIER[name]).removesuffix("_at"), single=order.round_id is None)
        raise ValidationError(f"Setze zuerst „{before}“.")
    field = f"{name}_at"
    setattr(current, field, timezone.now() if value else None)
    current.save(update_fields=[field])
    _log_step(order, step.label, value, by, current.partner)
    if name == "delivered" and value:
        notices.delivered(current, by=by)
    return True


@transaction.atomic
def set_ordered(shipment: Shipment, value: bool, *, by: Any) -> bool:
    return _set_step(shipment, "ordered", value, by)


@transaction.atomic
def set_delivered(shipment: Shipment, value: bool, *, by: Any) -> bool:
    """„geliefert“ bzw. bei Einzelbestellungen „verschickt“."""
    return _set_step(shipment, "delivered", value, by)


@transaction.atomic
def set_handed_out(shipment: Shipment, value: bool, *, by: Any) -> bool:
    return _set_step(shipment, "handed_out", value, by)


@transaction.atomic
def mark_partner(
    round_or_none: OrderRound | None,
    partner: str,
    step: Literal["ordered", "delivered"],
    *,
    by: Any,
    department: Department | None = None,
) -> int:
    """Sammelaktion je Partner-Shop über die nicht stornierten Bestellungen der Runde bzw. ohne Runde über die
    Einzelbestellungen von ``department``; „geliefert“ nur, wo schon bestellt ist. Anzahl der gesetzten Haken."""
    if step not in ("ordered", "delivered"):
        raise ValidationError("Diesen Haken gibt es nicht für alle auf einmal.")
    if round_or_none is not None:
        department = OrderRound.objects.select_related("department").get(pk=round_or_none.pk).department
    if not rights.can_manage_orders(by, department):
        raise PermissionDenied
    shipments = Shipment.objects.filter(
        order__round=round_or_none,
        order__department=department,
        order__cancelled_at__isnull=True,
        partner=partner,
        **{f"{step}_at__isnull": True},
    )
    if step == "delivered":
        shipments = shipments.filter(ordered_at__isnull=False)
    count = 0
    for shipment in shipments.select_related("order__person", "order__department").order_by("pk"):
        count += _apply_step(shipment, step, True, by)
    return count


# Leitung: Positionen ändern und anlegen


def _offered(order_round: OrderRound | None, products: Sequence[Product]) -> None:
    """Neue Positionen: in einer Runde nur ihre Produkte, sonst nur Produkte mit Einzelbestellung."""
    if order_round is None:
        for product in products:
            if not product.single_order_allowed:
                raise ValidationError(f"„{product.name}“ gibt es nur in einer Bestellrunde.")
        return
    offered = set(order_round.products.values_list("pk", flat=True))
    for product in products:
        if product.pk not in offered:
            raise ValidationError(f"„{product.name}“ ist nicht Teil der Bestellrunde.")


def _copy(line: OrderLine, quantity: int, note: str) -> OrderLine:
    return OrderLine(
        product_id=line.product_id,
        variant_id=line.variant_id,
        product_name=line.product_name,
        variant_name=line.variant_name,
        partner=line.partner,
        quantity=quantity,
        unit_price=line.unit_price,
        shipping_cost=line.shipping_cost,
        note=note,
    )


def _already_ordered(partner: str, *, in_round: bool = False) -> ValidationError:
    where = "in dieser Bestellrunde" if in_round else "für diese Bestellung"
    return ValidationError(
        f"Bei {partner} ist {where} schon beim Partner-Shop bestellt. Dort kommt nichts mehr dazu; "
        "Mengen verringern oder Positionen entfernen geht."
    )


INACTIVE_ONLY_LESS = "Die Abteilung ist deaktiviert. Mengen verringern oder Positionen entfernen geht, ergänzen nicht."


def _changed_lines(order: Order, lines: Sequence[LineInput | KeptLine]) -> list[OrderLine]:
    """Neue Positionen einer Bestellung: vorhandene behalten ihren Schnappschuss (auch bei gleichem Produkt und
    gleicher Variante), neue kommen aus dem Angebot. Versandkosten einmal je Produkt. Für Partner-Shops, bei denen
    schon bestellt ist, kommt nichts dazu: bei Rundenbestellungen wie beim Anlegen auf Ebene der Runde
    (``ordered_partners``), bei Einzelbestellungen je Bestellung. In deaktivierten Abteilungen kommt gar nichts dazu."""
    existing = {line.pk: line for line in order.lines.all()}
    by_item = {(line.product_id, line.variant_id, line.variant_name): line for line in existing.values()}
    ordered = {shipment.partner for shipment in order.shipments.all() if shipment.ordered_at}
    in_round = order.round is not None
    inactive = order.department is not None and not order.department.is_active
    if order.round is not None:
        ordered |= ordered_partners(order.round)
    result: list[OrderLine] = []
    added: list[LineInput] = []
    for entry in lines:
        if not isinstance(entry, KeptLine):
            if entry.quantity:
                added.append(entry)
            continue
        line = existing.get(entry.line.pk)
        if line is None:
            raise ValidationError("Die Positionen haben sich inzwischen geändert. Lade die Seite neu.")
        note = entry.note.strip()
        if entry.quantity < 0:
            raise ValidationError("Die Anzahl darf nicht negativ sein.")
        if len(note) > NOTE_LENGTH:
            raise ValidationError(f"Der Freitext ist zu lang (höchstens {NOTE_LENGTH} Zeichen).")
        if entry.quantity > line.quantity and inactive:
            raise ValidationError(INACTIVE_ONLY_LESS)
        if entry.quantity > line.quantity and line.partner in ordered:
            raise _already_ordered(line.partner, in_round=in_round)
        if entry.quantity:
            result.append(_copy(line, entry.quantity, note))
    if added and inactive:
        raise ValidationError(INACTIVE_ONLY_LESS)
    if added:
        entries = _resolve(added)
        if any(product.department != order.department for product, *_ in entries):
            raise ValidationError("Eine Bestellung gilt nur für Produkte von einem Anbieter.")
        _offered(order.round, [product for product, *_ in entries])
        for line in _build_lines(entries, single=order.round_id is None):
            old = by_item.get((line.product_id, line.variant_id, line.variant_name))
            new = line if old is None else _copy(old, line.quantity, line.note)
            if new.partner in ordered:
                raise _already_ordered(new.partner, in_round=in_round)
            result.append(new)
    if not result:
        raise ValidationError("Eine Bestellung braucht mindestens eine Position. Storniere sie stattdessen.")
    if order.round_id is None:
        # Schon bestellte Produkte behalten ihre Versandkosten, neue bekommen die aktuellen.
        shipping: dict[int, Decimal] = {}
        for lines_ in (result, list(existing.values())):
            found: dict[int, Decimal] = {}
            for line in lines_:
                found[line.product_id] = max(found.get(line.product_id, Decimal("0")), line.shipping_cost)
            shipping.update(found)
        for line in result:
            line.shipping_cost = shipping.pop(line.product_id, Decimal("0"))
    return result


@transaction.atomic
def update_lines(order: Order, lines: Sequence[LineInput | KeptLine], *, by: Any) -> Change:
    """Positionen durch die Leitung ändern, auch nach Bestätigung: der vorläufige Betrag wird neu berechnet, der
    bestätigte bleibt bis zur erneuten Bestätigung."""
    current = _locked(order)
    _require_manager(current, by)
    if current.cancelled_at:
        raise ValidationError("Die Bestellung ist storniert.")
    old_lines = list(current.lines.all())
    new_lines = _changed_lines(current, lines)
    old_total, total = current.estimated_total, _total(new_lines)
    if total > MAX_TOTAL:
        raise ValidationError("Der Betrag ist zu hoch.")
    if _key(old_lines) == _key(new_lines):
        return Change(current, changed=False, old_total=old_total, new_total=total)
    before, after = _text(old_lines), _text(new_lines)
    current.estimated_total = total
    current.save(update_fields=["estimated_total"])
    current.lines.all().delete()
    for line in new_lines:
        line.order = current
    OrderLine.objects.bulk_create(new_lines)
    dropped = _sync_shipments(current, new_lines)
    audit.log(
        Area.SHOP,
        "order_change",
        f"Bestellung {current.number} geändert",
        actor=by,
        person_id=current.person_id,
        changes={
            "Positionen": [before, after],
            "Vorläufiger Betrag": [str(old_total), str(total)],
            **_dropped_changes(dropped),
        },
    )
    notices.lines_changed(current, old_lines=before, new_lines=after, old_total=old_total, by=by)
    return Change(current, changed=True, old_total=old_total, new_total=total, old_lines=before, new_lines=after)


def create_for(person: Person, lines: Sequence[LineInput], *, by: Any, round: OrderRound | None = None) -> Order:
    """Die Leitung legt eine Bestellung für eine Person an, die bestellen darf – auch nach der Frist, solange für die
    betroffenen Partner-Shops der Runde nicht „beim Partner-Shop bestellt“ gesetzt ist. Eine stornierte Bestellung der
    Runde wird wieder aufgenommen und muss neu bestätigt werden („bezahlt“ bleibt)."""
    return _retry(lambda: _create_for(person, lines, by, round))


def _create_for(person: Person, lines: Sequence[LineInput], by: Any, round_: OrderRound | None) -> Order:
    person = Person.objects.get(pk=person.pk)
    if round_ is not None:
        round_ = OrderRound.objects.select_related("department").get(pk=round_.pk)
    entries = _resolve(lines)
    department = round_.department if round_ is not None else entries[0][0].department
    if not rights.can_manage_shop(by, department) or not rights.may_order(person, department):
        raise PermissionDenied
    if any(product.department != department for product, *_ in entries):
        raise ValidationError("Eine Bestellung gilt nur für Produkte von einem Anbieter.")
    _offered(round_, [product for product, *_ in entries])
    address: dict[str, str] = {}
    if round_ is None:
        address = _address(person)
    else:
        if names := ordered_partners(round_) & {product.partner for product, *_ in entries}:
            raise ValidationError(ordered_text(names))
    order = _store(person, department, round_, entries, address, by, by_manager=True)
    notices.created(order, lines=_text(list(order.lines.all())), by=by)
    return order


# Auskunft


def _moment(value: Any) -> str | None:
    return timezone.localtime(value).isoformat() if value else None


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _address_export(address: dict[str, str]) -> dict[str, str] | None:
    if not address:
        return None
    return {
        str(getattr(Person._meta.get_field(name), "verbose_name", name)): address.get(name, "")
        for name in ADDRESS_FIELDS
    }


def _shipment_export(order: Order, shipment: Shipment) -> dict[str, Any]:
    result: dict[str, Any] = {"Partner-Shop": shipment.partner}
    for step in shipment_steps(order, shipment):
        result[step.label] = _moment(step.done_at)
    return result


def export_person(person: Person) -> list[dict[str, Any]]:
    """Bestellungen der Person für die Auskunft (``privacy.export.collect``): Nummer, Shop, Runde, Stand, Beträge,
    Zahlungsinformationen, Lieferadresse, Positionen und Liefer-Stände mit Datum der Haken; feste Zahl Abfragen.
    Bestellungen, die die Person für andere aufgegeben hat, gehören in deren Auskunft."""
    orders = (
        Order.objects.filter(person=person)
        .select_related("department", "round", "created_by__person", "cancelled_by__person")
        .prefetch_related("lines", "shipments")
        .order_by("created_at", "pk")
    )
    return [
        {
            "Nummer": order.number,
            "Shop": f"Abteilung {order.department}" if order.department else "Verein",
            "Bestellrunde": order.round.name if order.round else None,
            "Art": "Sammelbestellung" if order.round_id else "Einzelbestellung",
            "Stand": status(order),
            "Aufgegeben am": _moment(order.created_at),
            "Aufgegeben von": order.created_by.display_name if order.created_by else None,
            "Vorläufiger Betrag": _money(order.estimated_total),
            "Bestätigter Betrag": _money(order.confirmed_total),
            "Betrag vorher": _money(order.previous_total),
            "Betrag bestätigt am": _moment(order.confirmed_at),
            "Zahlungsinformationen": order.payment_info,
            "Bezahlt am": _moment(order.paid_at),
            "Betrag beim Bezahlen": _money(order.paid_total),
            "Storniert am": _moment(order.cancelled_at),
            "Storniert von": order.cancelled_by.display_name if order.cancelled_by else None,
            "Lieferadresse": _address_export(order.address),
            "Positionen": [
                {
                    "Produkt": line.product_name,
                    "Variante": line.variant_name,
                    "Partner-Shop": line.partner,
                    "Anzahl": line.quantity,
                    "Preis": _money(line.unit_price),
                    "Versandkosten": _money(line.shipping_cost),
                    "Freitext": line.note,
                }
                for line in order.lines.all()
            ],
            "Liefer-Stände": [_shipment_export(order, shipment) for shipment in order.shipments.all()],
        }
        for order in orders
    ]
