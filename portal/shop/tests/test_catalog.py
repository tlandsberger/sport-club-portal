"""Produkte pflegen und finden (``shop.catalog``)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from portal.core.models import AuditEntry
from portal.events.tests import factories as f
from portal.people.models import ClubMembership
from portal.shop import catalog
from portal.shop.models import Product, Variant

from .factories import order_with_line, product, variant

pytestmark = pytest.mark.django_db


def names(user) -> set[str]:
    return set(catalog.products_for(user).values_list("name", flat=True))


def test_products_visible_for_members_and_representatives(users, turnen, athletics, child):
    product(turnen, name="Turnanzug")
    product(athletics, name="Spikes")
    product(None, name="Vereinsschal")
    tom = users["turnen_head"]  # Vereins- und Abteilungsmitglied Turnen
    assert names(tom) == {"Turnanzug", "Vereinsschal"}
    assert names(users["athletics_member"]) == {"Spikes", "Vereinsschal"}
    # Vertreter ohne eigene Mitgliedschaft sieht die Produkte der Abteilung und des Vereins des Kindes
    assert names(users["parent"]) == {"Turnanzug", "Vereinsschal"}
    # Vereinsleitung ohne Mitgliedschaft sieht keine Produkte zum Bestellen
    assert names(users["club_head"]) == set()


def test_club_products_need_active_club_membership(users, turnen):
    product(None, name="Vereinsschal")
    tom = users["turnen_head"]
    ClubMembership.objects.filter(person=tom.person).update(left_on=f.today() - timedelta(days=1))
    assert names(tom) == set()


def test_inactive_product_or_department_hidden(users, turnen):
    product(turnen, name="Turnanzug")
    product(turnen, name="Alt", is_active=False)
    tom = users["turnen_head"]
    assert names(tom) == {"Turnanzug"}
    turnen.is_active = False
    turnen.save()
    assert names(tom) == set()


def test_variant_price_falls_back_to_product(turnen):
    item = product(turnen, price="40.00")
    assert variant(item, "M").effective_price == Decimal("40.00")
    assert variant(item, "XL", price="45.50").effective_price == Decimal("45.50")


def test_delete_product_with_lines_refused(users, turnen):
    item = product(turnen)
    order_with_line(item, users["turnen_head"].person)
    with pytest.raises(ValidationError):
        catalog.delete_product(item, by=users["turnen_head"])
    assert Product.objects.filter(pk=item.pk).exists()
    catalog.deactivate_product(item, by=users["turnen_head"])
    item.refresh_from_db()
    assert not item.is_active
    assert AuditEntry.objects.filter(area="shop", action="product_deactivate").exists()


def test_delete_product_without_lines(users, turnen):
    item = product(turnen)
    variant(item)
    catalog.delete_product(item, by=users["turnen_head"])
    assert not Product.objects.exists() and not Variant.objects.exists()
    assert AuditEntry.objects.filter(area="shop", action="product_delete").exists()


def test_save_product_keeps_variant_ids_and_order(users, turnen):
    by = users["turnen_head"]
    item = Product(department=turnen, name="Shirt", price=Decimal("20"), partner="Sporthaus Beispiel")
    catalog.save_product(item, [Variant(name="S"), Variant(name="M", price=Decimal("22"))], by=by)
    small, medium = list(item.variants.all())
    assert (small.name, small.position, medium.price) == ("S", 0, Decimal("22.00"))
    medium.name = "M (neu)"
    catalog.save_product(item, [medium, Variant(name="L")], by=by)
    assert list(item.variants.values_list("name", flat=True)) == ["M (neu)", "L"]
    assert item.variants.get(name="M (neu)").pk == medium.pk
    entry = AuditEntry.objects.filter(area="shop", action="product_change").get()
    assert "Varianten" in entry.changes


def test_save_product_refuses_duplicate_variants(users, turnen):
    item = Product(department=turnen, name="Shirt", price=Decimal("20"), partner="Sporthaus Beispiel")
    with pytest.raises(ValidationError):
        catalog.save_product(item, [Variant(name="S"), Variant(name="S")], by=users["turnen_head"])
    assert not Product.objects.exists()


def test_line_keeps_snapshot_when_variant_removed(users, turnen):
    item = product(turnen)
    size = variant(item, "M")
    order = order_with_line(item, users["turnen_head"].person)
    line = order.lines.get()
    line.variant, line.variant_name = size, "M"
    line.save()
    catalog.save_product(item, [], by=users["turnen_head"])
    line.refresh_from_db()
    assert line.variant is None and line.variant_name == "M"


def test_settings_saved_and_logged(users, turnen):
    settings = catalog.settings_for(turnen)
    assert settings.pk is None and settings.payment_info == ""
    catalog.save_settings(settings, "Überweisung an Konto des Vereins", by=users["turnen_head"])
    assert catalog.settings_for(turnen).payment_info == "Überweisung an Konto des Vereins"
    assert catalog.settings_for(None).pk is None
    assert AuditEntry.objects.filter(area="shop", action="settings_change").count() == 1


def test_save_product_refuses_duplicate_variants_ignoring_case(users, turnen):
    item = Product(department=turnen, name="Shirt", price=Decimal("20"), partner="Sporthaus Beispiel")
    with pytest.raises(ValidationError):
        catalog.save_product(item, [Variant(name="xl"), Variant(name="XL ")], by=users["turnen_head"])
    assert not Product.objects.exists()


def test_image_logged_only_after_stored(users, turnen, png_bytes, settings, tmp_path, monkeypatch):
    from django.core.files.storage import FileSystemStorage
    from django.core.files.uploadedfile import SimpleUploadedFile

    settings.MEDIA_ROOT = tmp_path / "media"

    def broken(*args, **kwargs):
        raise OSError("Datenträger voll")

    monkeypatch.setattr(FileSystemStorage, "_save", broken)
    item = Product(department=turnen, name="Shirt", price=Decimal("20"), partner="Sporthaus Beispiel")
    upload = SimpleUploadedFile("bild.png", png_bytes)
    with pytest.raises(catalog.ImageError):
        catalog.save_product(item, [], by=users["turnen_head"], image=upload)
    item.refresh_from_db()
    assert not item.image
    assert not AuditEntry.objects.filter(area="shop", action="product_image").exists()
    monkeypatch.undo()
    catalog.save_product(item, [], by=users["turnen_head"], image=SimpleUploadedFile("bild.png", png_bytes))
    entry = AuditEntry.objects.get(area="shop", action="product_image")
    assert "Bild" in entry.summary
