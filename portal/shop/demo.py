"""Demo-Daten des Shops (``manage.py seed_demo``), angemeldet in ``apps.py``.

- Produkte: Leichtathletik „Trainingsanzug“ (nur Sammelbestellung) und „T-Shirt“ (auch einzeln, mit Namensdruck und
  Versandkosten), beim Verein „Vereinsschal“; Vorlage der Zahlungsinformationen für die Leichtathletik.
- Offene Vereinsrunde „Winter“ (Frist in zehn Tagen) mit Bestellungen von Petra für Mia und Emil.
- Geschlossene Runde „Herbst“ der Leichtathletik mit bestätigten Beträgen: Ben hat noch nicht bezahlt, Emil hat
  bezahlt, Anja hat alles erhalten. Dazu eine bezahlte Einzelbestellung für Emil.

Bestellungen und Runden entstehen direkt über die Modelle: ``notices`` verschickt nichts. Für die Leitung bleibt
nichts zu tun (alles bestätigt und beim Partner-Shop bestellt, nichts Geliefertes liegt zur Ausgabe), und Petra hat
nichts zu bezahlen, damit „Zu tun“ der anderen Demo-Seiten gleich bleibt.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.utils import timezone

from portal.accounts.models import User
from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.events import schedules
from portal.people.models import Person

from . import catalog
from .models import Order, OrderLine, OrderRound, Product, Shipment, Variant

PHASE = 6

SPORTS_SHOP = "Sporthaus Beispiel"
PRINT_SHOP = "Textildruck Muster"
PAYMENT_INFO = (
    "Bitte überweise den Betrag an den TSV Musterstadt, Abteilung Leichtathletik.\n"
    "IBAN: DE00 0000 0000 0000 0000 00\n"
    "Verwendungszweck: Bestellnummer und Name"
)

# Position: Produkt, Variante (Name), Anzahl, Freitext
Position = tuple[Product, str, int, str]


def create(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    if Product.objects.exists():
        return
    athletics = departments["Leichtathletik"]
    head, parent = persons["Lena"].user, persons["Petra"].user
    catalog.save_settings(catalog.settings_for(athletics), PAYMENT_INFO, by=head)

    suit = _product(
        athletics,
        "Trainingsanzug",
        "59.00",
        SPORTS_SHOP,
        head,
        variants=("152", "164", "S", "M", "L"),
        description="Jacke und Hose in den Vereinsfarben.",
    )
    shirt = _product(
        athletics,
        "T-Shirt",
        "18.00",
        PRINT_SHOP,
        head,
        variants=("152", "164", "S", "M", "L"),
        description="Funktionsshirt mit Vereinslogo.",
        single_order_allowed=True,
        shipping_cost=Decimal("4.90"),
        note_label="Namensdruck",
    )
    scarf = _product(
        None,
        "Vereinsschal",
        "12.00",
        SPORTS_SHOP,
        persons["Vera"].user,
        variants=("Blau", "Weiß"),
        description="Schal mit Vereinslogo.",
    )

    # Emil bekommt eine Adresse, damit sich für ihn einzeln bestellen lässt.
    emil = persons["Emil"]
    emil.street, emil.postal_code = "Beispielweg 1", "12345"
    emil.save(update_fields=["street", "postal_code"])

    winter = _round(None, "Winter", [scarf], _deadline(10))
    _order(winter, persons["Mia"], parent, [(scarf, "Blau", 1, "")])
    _order(winter, emil, parent, [(scarf, "Weiß", 1, "")])

    closed_at = _deadline(-14)
    autumn = _round(athletics, "Herbst", [suit, shirt], closed_at, closed_at=closed_at)
    ben = _order(autumn, persons["Ben"], persons["Ben"].user, [(suit, "M", 1, ""), (shirt, "M", 1, "Ben")])
    _progress(ben, ordered=True)
    child = _order(autumn, emil, parent, [(shirt, "164", 2, "Emil")])
    _progress(child, paid=True, ordered=True)
    anja = _order(autumn, persons["Anja"], persons["Anja"].user, [(suit, "S", 1, "")])
    _progress(anja, paid=True, ordered=True, handed_out=True)

    single = _order(None, emil, parent, [(shirt, "164", 1, "")])
    _progress(single, paid=True, ordered=True)


def _deadline(days: int) -> datetime:
    return schedules.local_datetime(timezone.localdate() + timedelta(days=days), time(20, 0))


def _product(
    department: Department | None,
    name: str,
    price: str,
    partner: str,
    by: User,
    *,
    variants: tuple[str, ...],
    **fields: object,
) -> Product:
    product = Product(department=department, name=name, price=Decimal(price), partner=partner, **fields)
    return catalog.save_product(product, [Variant(name=item) for item in variants], by=by)


def _round(
    department: Department | None,
    name: str,
    products: list[Product],
    closes_at: datetime,
    *,
    closed_at: datetime | None = None,
) -> OrderRound:
    item = OrderRound.objects.create(department=department, name=name, closes_at=closes_at, closed_at=closed_at)
    item.products.set(products)
    audit.log(Area.SHOP, "round_add", f"Bestellrunde „{name}“ angelegt", actor=None)
    return item


def _order(round_: OrderRound | None, person: Person, by: User, positions: list[Position]) -> Order:
    single = round_ is None
    lines = [
        OrderLine(
            product=product,
            variant=product.variants.get(name=variant),
            product_name=product.name,
            variant_name=variant,
            partner=product.partner,
            quantity=quantity,
            unit_price=product.price,
            shipping_cost=(product.shipping_cost or Decimal("0")) if single else Decimal("0"),
            note=note,
        )
        for product, variant, quantity, note in positions
    ]
    year = timezone.localdate().year
    address = {"street": person.street, "postal_code": person.postal_code, "city": person.city, "country": ""}
    order = Order.objects.create(
        department=positions[0][0].department,
        round=round_,
        person=person,
        created_by=by,
        number=f"{year}-{Order.objects.count() + 1:04d}",
        estimated_total=sum((line.unit_price * line.quantity + line.shipping_cost for line in lines), Decimal("0")),
        address=address if single else {},
    )
    for line in lines:
        line.order = order
    OrderLine.objects.bulk_create(lines)
    Shipment.objects.bulk_create(Shipment(order=order, partner=name) for name in sorted({x.partner for x in lines}))
    audit.log(Area.SHOP, "order_place", f"Bestellung {order.number} aufgegeben", actor=by, person_id=person.pk)
    return order


def _progress(order: Order, *, paid: bool = False, ordered: bool = False, handed_out: bool = False) -> None:
    """Betrag bestätigen und die Haken setzen (ohne Benachrichtigungen)."""
    now = timezone.now()
    order.confirmed_at, order.confirmed_total = now, order.estimated_total
    order.payment_info = PAYMENT_INFO
    if paid:
        order.paid_at, order.paid_total = now, order.estimated_total
    order.save(update_fields=["confirmed_at", "confirmed_total", "payment_info", "paid_at", "paid_total"])
    if ordered:
        order.shipments.update(ordered_at=now)
    if handed_out:
        order.shipments.update(delivered_at=now, handed_out_at=now)
