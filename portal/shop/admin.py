"""Technische Verwaltung des Shops: Produkte, Runden und Einstellungen nur für Korrekturen (protokolliert von
``PortalAdmin``); Bestellungen und Nummernzähler nur lesend, sie ändern sich nur über die Services im Portal."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import PortalAdmin, ReadOnlyAdmin, ReadOnlyInline

from .models import Order, OrderLine, OrderNumber, OrderRound, Product, Shipment, ShopSettings, Variant


class VariantInline(admin.TabularInline):
    model = Variant
    extra = 0


@admin.register(Product)
class ProductAdmin(PortalAdmin):
    list_display = ("name", "department", "price", "partner", "single_order_allowed", "is_active")
    list_filter = ("department", "is_active", "single_order_allowed")
    search_fields = ("name", "partner")
    # Bilder nur über das Portal (``shop.images`` prüft Endung und Größe und legt sie unter ``shop/<Produkt>/`` ab).
    readonly_fields = ("image",)
    inlines = [VariantInline]


@admin.register(OrderRound)
class OrderRoundAdmin(PortalAdmin):
    list_display = ("name", "department", "closes_at", "closed_at")
    list_filter = ("department",)
    search_fields = ("name",)
    filter_horizontal = ("products",)


class OrderLineInline(ReadOnlyInline):
    model = OrderLine
    fields = ("product_name", "variant_name", "partner", "quantity", "unit_price", "shipping_cost", "note")


class ShipmentInline(ReadOnlyInline):
    model = Shipment
    fields = ("partner", "ordered_at", "delivered_at", "handed_out_at")


@admin.register(Order)
class OrderAdmin(ReadOnlyAdmin):
    """Nur ansehen: Bestellungen ändern sich nur im Portal (``shop.services``)."""

    list_display = ("number", "person", "department", "round", "estimated_total", "confirmed_total", "paid_at")
    list_filter = ("department",)
    search_fields = ("number", "person__first_name", "person__last_name")
    inlines = [OrderLineInline, ShipmentInline]

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Nie auf den Seiten der Bestellungen. Beim Löschen einer Person fragt Django dieselbe Methode; dort bleibt es
        erlaubt, sonst ließe sich die Person nicht mehr löschen (Bestellungen hängen per CASCADE an ihr)."""
        match = request.resolver_match
        if match is None or (match.url_name or "").startswith("shop_order_"):
            return False
        return super().has_delete_permission(request, obj)


@admin.register(ShopSettings)
class ShopSettingsAdmin(PortalAdmin):
    list_display = ("__str__", "department")


@admin.register(OrderNumber)
class OrderNumberAdmin(ReadOnlyAdmin):
    """Nur ansehen: Der Zähler verhindert, dass Bestellnummern neu vergeben werden."""

    list_display = ("year", "last")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
