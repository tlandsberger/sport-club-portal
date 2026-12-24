"""Seiten der Verwaltung (Produkte, Reiter, Einstellungen), Bilder und „Shop“ in „Ich“."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from portal.core import areas
from portal.core.models import AuditEntry
from portal.shop import images
from portal.shop.models import Product, ShopSettings

from .factories import order_with_line, product, variant

pytestmark = pytest.mark.django_db

NOTICE = (
    "Preise und Versandkosten können sich ändern. Den endgültigen Betrag bestätigt die Leitung nach der Bestellung."
)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def form_data(**extra) -> dict:
    data = {
        "name": "Trainingsanzug",
        "description": "Mit Vereinslogo",
        "price": "40.00",
        "partner": "Sporthaus Beispiel",
        "single_order_allowed": "on",
        "shipping_cost": "4.90",
        "note_label": "Namensdruck",
        "is_active": "on",
        "varianten-TOTAL_FORMS": "3",
        "varianten-INITIAL_FORMS": "0",
        "varianten-MIN_NUM_FORMS": "0",
        "varianten-MAX_NUM_FORMS": "1000",
        "varianten-0-name": "M",
        "varianten-0-price": "",
        "varianten-1-name": "XL",
        "varianten-1-price": "45.00",
        "varianten-2-name": "",
        "varianten-2-price": "",
    }
    data.update(extra)
    return data


def test_product_form_crud_and_audit(users, client_for, turnen):
    client = client_for("turnen_head")
    response = client.post(reverse("shop_product_new", args=[turnen.pk]), form_data())
    assert response.status_code == 302
    assert response["Location"] == reverse("shop_manage", args=[turnen.pk])
    item = Product.objects.get()
    assert item.department == turnen and item.shipping_cost == Decimal("4.90") and item.note_label == "Namensdruck"
    assert [(v.name, v.price) for v in item.variants.all()] == [("M", None), ("XL", Decimal("45.00"))]
    added = AuditEntry.objects.get(area="shop", action="product_add")
    assert "Trainingsanzug" in added.summary and added.actor == users["turnen_head"]

    page = client.get(reverse("shop_manage", args=[turnen.pk]))
    assert page.status_code == 200 and "Trainingsanzug" in page.content.decode()

    edit_url = reverse("shop_product_edit", args=[turnen.pk, item.pk])
    assert client.get(edit_url).status_code == 200
    medium, large = item.variants.all()
    data = form_data(
        name="Anzug",
        price="42.00",
        **{
            "varianten-INITIAL_FORMS": "2",
            "varianten-0-id": str(medium.pk),
            "varianten-1-id": str(large.pk),
            "varianten-1-DELETE": "on",
        },
    )
    assert client.post(edit_url, data).status_code == 302
    item.refresh_from_db()
    assert item.name == "Anzug" and item.price == Decimal("42.00")
    assert list(item.variants.values_list("pk", flat=True)) == [medium.pk]
    changed = AuditEntry.objects.get(area="shop", action="product_change")
    assert changed.changes["Name"] == ["Trainingsanzug", "Anzug"]

    response = client.post(reverse("shop_product_delete", args=[turnen.pk, item.pk]), {"confirmed": "1"})
    assert response.status_code == 302 and not Product.objects.exists()
    assert AuditEntry.objects.filter(area="shop", action="product_delete").exists()


def test_product_form_rejects_duplicate_variants(client_for, turnen):
    client = client_for("turnen_head")
    response = client.post(reverse("shop_product_new", args=[turnen.pk]), form_data(**{"varianten-1-name": "M"}))
    assert response.status_code == 200
    assert "Jede Variante darf nur einmal vorkommen." in response.content.decode()
    assert not Product.objects.exists()


def test_delete_ordered_product_refused_in_view(users, client_for, turnen):
    item = product(turnen)
    order_with_line(item, users["turnen_head"].person)
    client = client_for("turnen_head")
    url = reverse("shop_product_delete", args=[turnen.pk, item.pk])
    assert client.post(url).status_code == 302  # ohne Bestätigung: Rückfrage
    response = client.post(url, {"confirmed": "1"}, follow=True)
    assert "lässt sich nicht löschen" in response.content.decode()
    assert Product.objects.filter(pk=item.pk).exists()
    client.post(reverse("shop_product_deactivate", args=[turnen.pk, item.pk]))
    item.refresh_from_db()
    assert not item.is_active


@pytest.mark.parametrize("url_name", ["shop_manage", "shop_rounds", "shop_single_orders", "shop_settings"])
def test_tab_pages_rights(users, client_for, turnen, athletics, url_name):
    url = reverse(url_name, args=[turnen.pk])
    assert client_for("turnen_head").get(url).status_code == 200
    assert client_for("turnen_admin").get(url).status_code == 200
    for name in ("trainer", "parent", "athletics_member"):
        assert client_for(name).get(url).status_code == 404, name
    assert client_for("turnen_head").get(reverse(url_name, args=[athletics.pk])).status_code == 404
    club = reverse(url_name, args=["verein"])
    assert client_for("club_admin").get(club).status_code == 200
    assert client_for("turnen_head").get(club).status_code == 403
    assert client_for("athletics_member").get(club).status_code == 404
    assert client_for("turnen_head").get(reverse(url_name, args=["999"])).status_code == 404


def test_product_of_other_owner_not_found(client_for, turnen, athletics):
    item = product(athletics)
    client = client_for("club_head")
    assert client.get(reverse("shop_product_edit", args=[turnen.pk, item.pk]), follow=True).status_code == 404
    assert client_for("turnen_head").get(reverse("shop_product_edit", args=[turnen.pk, item.pk])).status_code == 404


def test_club_area_with_department_filter(users, client_for, turnen):
    """Vereinsleitung ohne Amt in der Abteilung landet im Verein mit Filter und pflegt dort die Produkte der
    Abteilung."""
    product(turnen, name="Turnanzug")
    product(None, name="Vereinsschal")
    client = client_for("club_head")
    response = client.get(reverse("shop_manage", args=[turnen.pk]))
    assert response.status_code == 302
    assert response["Location"] == f"{reverse('shop_manage', args=['verein'])}?abteilung={turnen.pk}"
    page = client.get(response["Location"]).content.decode()
    assert "Turnanzug" in page and "Vereinsschal" not in page


def test_settings_form(users, client_for, turnen):
    client = client_for("turnen_admin")
    url = reverse("shop_settings", args=[turnen.pk])
    response = client.post(url, {"payment_info": "Bitte überweise den Betrag an die Abteilung."})
    assert response.status_code == 302
    assert ShopSettings.objects.get(department=turnen).payment_info == "Bitte überweise den Betrag an die Abteilung."
    assert AuditEntry.objects.filter(area="shop", action="settings_change").exists()
    assert "Bitte überweise" in client.get(url).content.decode()


def test_image_upload_checked_and_served_with_rights(
    users, client_for, turnen, png_bytes, django_capture_on_commit_callbacks
):
    client = client_for("turnen_head")
    url = reverse("shop_product_new", args=[turnen.pk])
    bad = SimpleUploadedFile("bild.exe", b"MZ")
    response = client.post(url, {**form_data(), "upload": bad})
    assert response.status_code == 200 and not Product.objects.exists()
    huge = SimpleUploadedFile("bild.png", b"0" * (images.MAX_BYTES + 1))
    response = client.post(url, {**form_data(), "upload": huge})
    assert response.status_code == 200 and "zu groß" in response.content.decode()
    assert not Product.objects.exists()

    good = SimpleUploadedFile("Foto Anzug.PNG", png_bytes, content_type="image/png")
    assert client.post(url, {**form_data(), "upload": good}).status_code == 302
    item = Product.objects.get()
    assert item.image.name.startswith(f"shop/{item.pk}/") and item.image.name.endswith(".png")
    assert "Foto" not in item.image.name

    image_url = reverse("shop_product_image", args=[item.pk])
    member = client_for("trainer")  # Mitglied Turnen
    response = member.get(image_url)
    assert response.status_code == 200
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Type"] == "image/png"
    assert "sandbox" in response["Content-Security-Policy"]
    assert b"".join(response.streaming_content) == png_bytes
    assert client_for("parent").get(image_url).status_code == 200  # Vertreter des Kindes in Turnen
    assert client_for("athletics_member").get(image_url).status_code == 404
    assert client_for("club_admin").get(image_url).status_code == 200  # verwaltet die Abteilung

    # Ersetzen und Entfernen
    old = item.image.name
    storage = item.image.storage
    edit_url = reverse("shop_product_edit", args=[turnen.pk, item.pk])
    replacement = SimpleUploadedFile("neu.jpg", b"jpeg-bytes")
    with django_capture_on_commit_callbacks(execute=True):
        client.post(edit_url, {**form_data(), "upload": replacement})
    item.refresh_from_db()
    assert item.image.name.endswith(".jpg") and not storage.exists(old)
    with django_capture_on_commit_callbacks(execute=True):
        client.post(edit_url, {**form_data(), "remove_image": "on"})
    item.refresh_from_db()
    assert not item.image
    assert client_for("trainer").get(image_url).status_code == 404


def test_inactive_product_image_hidden_for_members(client_for, turnen, png_bytes):
    item = product(turnen, is_active=False)
    item.image.save("bild.png", SimpleUploadedFile("bild.png", png_bytes))
    url = reverse("shop_product_image", args=[item.pk])
    assert client_for("trainer").get(url).status_code == 404
    assert client_for("turnen_head").get(url).status_code == 200


def test_my_shop_lists_visible_products_with_notice(users, client_for, turnen, athletics):
    item = product(turnen, name="Turnanzug")
    variant(item, "XL", price="45.00")
    product(athletics, name="Spikes")
    page = client_for("parent").get(reverse("my_shop")).content.decode()
    assert "Turnanzug" in page and "45,00 €" in page and "Spikes" not in page
    assert NOTICE in page


def test_personal_menu_item(users, turnen, child):
    def labels(name):
        from portal.accounts.models import User

        return [item.label for item in areas.menu(areas.PERSONAL, User.objects.get(pk=users[name].pk))]

    assert "Shop" not in labels("parent")
    item = product(turnen)
    assert "Shop" in labels("parent") and "Shop" in labels("trainer")
    assert "Shop" not in labels("athletics_member")
    # Mit eigener Bestellung bleibt der Punkt, auch wenn das Produkt nicht mehr angeboten wird
    order_with_line(item, users["athletics_member"].person)
    item.is_active = False
    item.save()
    assert "Shop" in labels("athletics_member")
    assert "Shop" not in labels("trainer")


WRITE_VIEWS = [
    ("shop_product_new", "get", False),
    ("shop_product_new", "post", False),
    ("shop_product_edit", "get", True),
    ("shop_product_edit", "post", True),
    ("shop_product_deactivate", "post", True),
    ("shop_product_delete", "post", True),
    ("shop_settings", "post", False),
]


def _call(client, url_name, method, scope, item):
    args = [scope, item.pk] if url_name.startswith("shop_product_") and url_name != "shop_product_new" else [scope]
    url = reverse(url_name, args=args)
    if method == "get":
        return client.get(url)
    data = {**form_data(name="Geändert"), "confirmed": "1", "payment_info": "Geändert"}
    return client.post(url, data)


def _state():
    return (
        list(Product.objects.order_by("pk").values_list("pk", "name", "is_active")),
        list(ShopSettings.objects.values_list("department_id", "payment_info")),
        AuditEntry.objects.filter(area="shop").count(),
    )


@pytest.mark.parametrize(("url_name", "method", "needs_product"), WRITE_VIEWS)
def test_write_views_rights(users, client_for, turnen, athletics, url_name, method, needs_product):
    """Schreibende Seiten: ohne Recht 404 (Verein für Verwalter anderer Shops 403), Produkte anderer Eigentümer 404;
    danach nichts geändert und nichts protokolliert."""
    own = product(turnen, name="Turnanzug")
    club_item = product(None, name="Vereinsschal")
    foreign = product(athletics, name="Spikes")
    before = _state()
    for name in ("trainer", "parent", "athletics_member"):
        assert _call(client_for(name), url_name, method, turnen.pk, own).status_code == 404, name
    assert _call(client_for("turnen_head"), url_name, method, "verein", club_item).status_code == 403
    if needs_product:
        # Produkt einer anderen Abteilung über die eigene Abteilung angesprochen
        assert _call(client_for("turnen_head"), url_name, method, turnen.pk, foreign).status_code == 404
        assert _call(client_for("turnen_head"), url_name, method, turnen.pk, club_item).status_code == 404
    assert _state() == before


def test_image_store_failure_shows_error(users, client_for, turnen, png_bytes, monkeypatch):
    from django.core.files.storage import FileSystemStorage

    def broken(*args, **kwargs):
        raise OSError("Datenträger voll")

    monkeypatch.setattr(FileSystemStorage, "_save", broken)
    client = client_for("turnen_head")
    upload = SimpleUploadedFile("bild.png", png_bytes)
    response = client.post(
        reverse("shop_product_new", args=[turnen.pk]), {**form_data(), "upload": upload}, follow=True
    )
    assert response.status_code == 200
    assert "ließ sich nicht speichern" in response.content.decode()
    item = Product.objects.get()
    assert not item.image
    assert response.redirect_chain[-1][0] == reverse("shop_product_edit", args=[turnen.pk, item.pk])
