"""Shop: Produkte mit Varianten, Bestellrunden, Bestellungen mit Positionen und Liefer-Ständen je Partner-Shop sowie die
Einstellungen je Eigentümer (Abteilung, ``None`` = Verein; wie ``Event.department``, ADR 0008).

Positionen sind Schnappschüsse: Name, Variante, Partner-Shop und Preis bleiben, auch wenn das Produkt sich ändert.
Bilder liegen unter ``MEDIA_ROOT/shop/<Produkt>/<Zufall>.<Endung>`` und werden nur über ``shop.images`` ausgeliefert.
"""

from __future__ import annotations

import secrets
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone


def _owner(**extra: Any) -> models.ForeignKey[Any, Any]:
    return models.ForeignKey(
        "club.Department",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Abteilung",
        help_text="Leer = Verein.",
        **extra,
    )


def image_path(instance: Product, filename: str) -> str:
    """Zufälliger Name je Produkt; vom hochgeladenen Namen bleibt nur die Endung."""
    return f"shop/{instance.pk}/{secrets.token_hex(16)}{Path(filename).suffix.lower()}"


class Product(models.Model):
    department = _owner(related_name="shop_products")
    name = models.CharField("Name", max_length=200)
    description = models.TextField("Beschreibung", blank=True)
    image = models.FileField("Bild", upload_to=image_path, max_length=200, blank=True)
    price = models.DecimalField("Preis", max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    partner = models.CharField("Partner-Shop", max_length=200)
    single_order_allowed = models.BooleanField("Auch als Einzelbestellung", default=False)
    shipping_cost = models.DecimalField(
        "Versandkosten bei Einzelbestellung",
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    note_label = models.CharField("Bezeichnung des Freitexts", max_length=60, blank=True)
    is_active = models.BooleanField("Aktiv", default=True)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "Produkt"
        verbose_name_plural = "Produkte"

    def __str__(self) -> str:
        return self.name


class Variant(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants", verbose_name="Produkt")
    name = models.CharField("Name", max_length=60)
    price = models.DecimalField(
        "Eigener Preis",
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    position = models.PositiveIntegerField("Position", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Variante"
        verbose_name_plural = "Varianten"

    def __str__(self) -> str:
        return self.name

    @property
    def effective_price(self) -> Decimal:
        """Eigener Preis, sonst der Preis des Produkts."""
        return self.price if self.price is not None else self.product.price


class OrderRound(models.Model):
    department = _owner(related_name="shop_rounds")
    name = models.CharField("Name", max_length=200)
    closes_at = models.DateTimeField("Frist")
    closed_at = models.DateTimeField("Geschlossen", null=True, blank=True)
    products = models.ManyToManyField(Product, related_name="rounds", blank=True, verbose_name="Produkte")
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["-closes_at", "pk"]
        verbose_name = "Bestellrunde"
        verbose_name_plural = "Bestellrunden"

    def __str__(self) -> str:
        return self.name

    @property
    def is_open(self) -> bool:
        return self.closed_at is None and timezone.now() < self.closes_at


class Order(models.Model):
    department = _owner(related_name="shop_orders")
    round = models.ForeignKey(
        OrderRound,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
        verbose_name="Bestellrunde",
    )
    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="shop_orders", verbose_name="Person"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Aufgegeben von",
    )
    number = models.CharField("Nummer", max_length=20, unique=True)
    estimated_total = models.DecimalField("Vorläufiger Betrag", max_digits=8, decimal_places=2)
    confirmed_total = models.DecimalField("Bestätigter Betrag", max_digits=8, decimal_places=2, null=True, blank=True)
    payment_info = models.TextField("Zahlungsinformationen", blank=True)
    previous_total = models.DecimalField("Betrag vorher", max_digits=8, decimal_places=2, null=True, blank=True)
    confirmed_at = models.DateTimeField("Betrag bestätigt", null=True, blank=True)
    paid_at = models.DateTimeField("Bezahlt", null=True, blank=True)
    paid_total = models.DecimalField("Betrag beim Bezahlen", max_digits=8, decimal_places=2, null=True, blank=True)
    cancelled_at = models.DateTimeField("Storniert", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Storniert von",
    )
    address = models.JSONField("Lieferadresse", default=dict, blank=True)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "pk"]
        verbose_name = "Bestellung"
        verbose_name_plural = "Bestellungen"
        constraints = [
            models.UniqueConstraint(
                fields=["round", "person"], condition=Q(round__isnull=False), name="shop_one_order_per_round"
            ),
        ]

    def __str__(self) -> str:
        return self.number

    @property
    def difference(self) -> Decimal | None:
        """Nach „bezahlt“ geänderter Betrag: bestätigter minus bezahlter, ``None`` ohne Unterschied."""
        if self.paid_at is None or self.paid_total is None or self.confirmed_total is None:
            return None
        return (self.confirmed_total - self.paid_total) or None


class OrderNumber(models.Model):
    """Zuletzt vergebene Bestellnummer je Jahr, damit Nummern auch nach dem Löschen nie neu vergeben werden."""

    year = models.PositiveIntegerField("Jahr", unique=True)
    last = models.PositiveIntegerField("Zuletzt vergeben", default=0)

    class Meta:
        ordering = ["year"]
        verbose_name = "Nummernzähler"
        verbose_name_plural = "Nummernzähler"

    def __str__(self) -> str:
        return f"{self.year}: {self.last}"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines", verbose_name="Bestellung")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="lines", verbose_name="Produkt")
    variant = models.ForeignKey(
        Variant, on_delete=models.SET_NULL, null=True, blank=True, related_name="lines", verbose_name="Variante"
    )
    product_name = models.CharField("Produkt (Name)", max_length=200)
    variant_name = models.CharField("Variante (Name)", max_length=60, blank=True)
    partner = models.CharField("Partner-Shop", max_length=200)
    quantity = models.PositiveIntegerField("Anzahl", validators=[MinValueValidator(1)])
    unit_price = models.DecimalField("Preis", max_digits=8, decimal_places=2)
    shipping_cost = models.DecimalField("Versandkosten", max_digits=8, decimal_places=2, default=Decimal("0"))
    note = models.CharField("Freitext", max_length=200, blank=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Position"
        verbose_name_plural = "Positionen"
        constraints = [models.CheckConstraint(condition=Q(quantity__gte=1), name="shop_line_quantity_positive")]

    def __str__(self) -> str:
        return f"{self.product_name} {self.variant_name}".strip()


class Shipment(models.Model):
    """Liefer-Stand einer Bestellung je Partner-Shop: beim Partner-Shop bestellt, geliefert bzw. verschickt,
    ausgegeben (nur Sammelbestellung)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="shipments", verbose_name="Bestellung")
    partner = models.CharField("Partner-Shop", max_length=200)
    ordered_at = models.DateTimeField("Beim Partner-Shop bestellt", null=True, blank=True)
    delivered_at = models.DateTimeField("Geliefert bzw. verschickt", null=True, blank=True)
    handed_out_at = models.DateTimeField("Ausgegeben", null=True, blank=True)

    class Meta:
        ordering = ["partner", "pk"]
        verbose_name = "Liefer-Stand"
        verbose_name_plural = "Liefer-Stände"
        constraints = [models.UniqueConstraint(fields=["order", "partner"], name="shop_one_shipment_per_partner")]

    def __str__(self) -> str:
        return f"{self.order} · {self.partner}"


class ShopSettings(models.Model):
    """Einstellungen des Shops je Eigentümer: Vorlage der Zahlungsinformationen (Freitext ohne Platzhalter)."""

    department = models.OneToOneField(
        "club.Department",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        unique=True,
        related_name="shop_settings",
        verbose_name="Abteilung",
        help_text="Leer = Verein.",
    )
    payment_info = models.TextField(
        "Zahlungsinformationen",
        blank=True,
        help_text="Vorlage für jede Bestellung, z. B. Kontoverbindung und Verwendungszweck. Beim Bestätigen änderbar.",
    )

    class Meta:
        verbose_name = "Einstellungen des Shops"
        verbose_name_plural = "Einstellungen des Shops"
        constraints = [
            models.UniqueConstraint(
                fields=["department"], condition=Q(department__isnull=True), name="shop_one_club_settings"
            ),
        ]

    def __str__(self) -> str:
        return f"Shop {self.department or 'Verein'}"


def open_orders_q() -> Q:
    """Bedingung „offen“ für Bestellungen, ohne eigene Abfrage: nicht storniert und nicht abgeschlossen, also nicht
    bezahlt oder ein Liefer-Stand noch nicht ausgegeben (Sammelbestellung) bzw. verschickt (Einzelbestellung). Das
    Gegenstück zu ``services.is_closed`` für Abfragen."""
    shipments = Shipment.objects.filter(order=OuterRef("pk"))
    undone = (Q(round__isnull=False) & Exists(shipments.filter(handed_out_at__isnull=True))) | (
        Q(round__isnull=True) & Exists(shipments.filter(delivered_at__isnull=True))
    )
    return Q(cancelled_at__isnull=True) & (Q(paid_at__isnull=True) | undone)
