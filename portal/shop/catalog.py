"""Produkte und Bestellrunden pflegen und finden. Rechte prüfen die Views (``rights.can_manage_shop``); jede Änderung
landet im Änderungsprotokoll (``Area.SHOP``)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, Q, QuerySet
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.people import rights as people_rights
from portal.people.models import ClubMembership, DepartmentMembership, Person

from . import images, notices
from .models import OrderRound, Product, Shipment, ShopSettings, Variant
from .rights import current_membership_q, family_ids_q, visible_orders

PRODUCT_FIELDS = (
    "name",
    "description",
    "price",
    "partner",
    "single_order_allowed",
    "shipping_cost",
    "note_label",
    "is_active",
)
VARIANTS_LABEL = "Varianten"
FUTURE_DEADLINE = "Die Frist muss in der Zukunft liegen."


class ImageError(ValidationError):
    """Das Produkt ist gespeichert, das Bild aber nicht (z. B. Datenträger voll)."""


def owner_name(department: Department | None) -> str:
    return "des Vereins" if department is None else f"von {department.name}"


def _variants_text(variants: Sequence[Variant]) -> str:
    return ", ".join(
        f"{variant.name} ({variant.price} €)" if variant.price is not None else variant.name for variant in variants
    )


def _state(product: Product) -> dict[str, Any]:
    """Lesbare Werte für ``audit.diff``: Felder und Varianten (das Bild protokolliert ``_save_image``)."""
    fresh = Product.objects.filter(pk=product.pk).first() if product.pk else None
    if fresh is None:
        return {}
    values = audit.snapshot(fresh, PRODUCT_FIELDS)
    values[VARIANTS_LABEL] = _variants_text(list(fresh.variants.all()))
    return values


def save_product(
    product: Product,
    variants: Sequence[Variant],
    *,
    by: Any,
    image: Any = None,
    remove_image: bool = False,
) -> Product:
    """Produkt mit seinen Varianten speichern: Varianten in der gegebenen Reihenfolge (vorhandene behalten ihre ID,
    damit Positionen auf sie zeigen); fehlende Varianten werden gelöscht (Positionen behalten den Namen als
    Schnappschuss). ``image``: neues Bild (geprüft mit ``images.check``), ``remove_image``: Bild entfernen. Die Datei
    wird erst nach der kurzen Schreibtransaktion abgelegt."""
    if image is not None:
        images.check(image)
    names = [variant.name.strip() for variant in variants]
    if any(not name for name in names):
        raise ValidationError("Jede Variante braucht einen Namen.")
    if len({name.casefold() for name in names}) != len(names):
        raise ValidationError("Jede Variante darf nur einmal vorkommen.")
    is_new = product.pk is None
    before = _state(product)
    with transaction.atomic():
        product.save()
        kept: list[int] = []
        for position, variant in enumerate(variants):
            if variant.pk is not None and variant.product_id != product.pk:
                raise ValidationError("Die Variante gehört zu einem anderen Produkt.")
            variant.product = product
            variant.name = variant.name.strip()
            variant.position = position
            variant.save()
            kept.append(variant.pk)
        product.variants.exclude(pk__in=kept).delete()
        after = _state(product)
        changes = audit.diff(before, after, audit.labels_for(Product, PRODUCT_FIELDS))
        verb = "angelegt" if is_new else "geändert"
        if is_new or changes:
            audit.log(
                Area.SHOP,
                "product_add" if is_new else "product_change",
                f"Produkt „{product.name}“ {owner_name(product.department)} {verb}",
                actor=by,
                changes=changes,
            )
    if image is not None or (remove_image and product.image):
        _save_image(product, image, by=by)
    return product


def _save_image(product: Product, image: Any, *, by: Any) -> None:
    """Bild ablegen bzw. entfernen und erst danach protokollieren; scheitert das Speichern, ``ImageError``."""
    try:
        if image is not None:
            images.store(product, image)
        else:
            images.clear(product)
    except OSError as problem:
        raise ImageError("Das Bild ließ sich nicht speichern. Versuche es noch einmal.") from problem
    verb = "geändert" if image is not None else "entfernt"
    audit.log(
        Area.SHOP,
        "product_image",
        f"Bild von Produkt „{product.name}“ {owner_name(product.department)} {verb}",
        actor=by,
    )


@transaction.atomic
def deactivate_product(product: Product, *, by: Any) -> None:
    """Produkt nicht mehr anbieten; bestehende Bestellungen bleiben."""
    if not product.is_active:
        return
    product.is_active = False
    product.save(update_fields=["is_active"])
    audit.log(
        Area.SHOP,
        "product_deactivate",
        f"Produkt „{product.name}“ {owner_name(product.department)} deaktiviert",
        actor=by,
        changes={"Aktiv": [True, False]},
    )


def delete_product(product: Product, *, by: Any) -> None:
    """Produkt löschen, nur solange es in keiner Bestellung vorkommt; sonst ``ValidationError`` (dann deaktivieren)."""
    with transaction.atomic():
        if product.lines.exists():
            raise ValidationError("Das Produkt wurde schon bestellt und lässt sich nicht löschen. Deaktiviere es.")
        audit.log(
            Area.SHOP,
            "product_delete",
            f"Produkt „{product.name}“ {owner_name(product.department)} gelöscht",
            actor=by,
        )
        product.delete()


def products_for(user: Any) -> QuerySet[Product]:
    """Aktive Produkte, die der Benutzer sieht: der Abteilungen (aktiv), in denen er oder eine vertretene Person heute
    aktives Mitglied ist, und des Vereins, wenn er oder eine vertretene Person heute aktives Vereinsmitglied ist. Eine
    Abfrage (Unterabfragen)."""
    own = people_rights.person_of(user)
    if own is None:
        return Product.objects.none()
    family = family_ids_q(own)
    club = ClubMembership.objects.filter(current_membership_q(), family)
    departments = DepartmentMembership.objects.filter(current_membership_q(), family).values("department_id")
    return Product.objects.filter(is_active=True).filter(
        (Q(department__isnull=True) & Q(Exists(club))) | Q(department__is_active=True, department_id__in=departments)
    )


def settings_for(department: Department | None) -> ShopSettings:
    """Einstellungen des Eigentümers; ungespeichert mit leeren Werten, wenn es noch keine gibt."""
    return ShopSettings.objects.filter(department=department).first() or ShopSettings(department=department)


@transaction.atomic
def save_settings(settings: ShopSettings, payment_info: str, *, by: Any) -> ShopSettings:
    before = settings.payment_info if settings.pk else ""
    settings.payment_info = payment_info.strip()
    if settings.pk and before == settings.payment_info:
        return settings
    settings.save()
    audit.log(
        Area.SHOP,
        "settings_change",
        f"Einstellungen des Shops {owner_name(settings.department)} geändert",
        actor=by,
        changes={"Zahlungsinformationen": [before, settings.payment_info]},
    )
    return settings


def has_shop(user: Any) -> bool:
    """Punkt „Shop“ in „Ich“: sichtbare Produkte oder eigene Bestellungen (``shop_state``)."""
    return any(shop_state(user))


def shop_state(user: Any) -> tuple[bool, bool]:
    """Ob der Benutzer Produkte sieht (``products_for``) und ob es eigene Bestellungen bzw. die vertretener Personen
    gibt (``rights.visible_orders``). Eine Abfrage."""
    own = people_rights.person_of(user)
    if own is None:
        return False, False
    row = (
        Person.objects.filter(pk=own.pk)
        .annotate(products=Exists(products_for(user)), orders=Exists(visible_orders(user)))
        .values_list("products", "orders")
        .first()
    )
    return (False, False) if row is None else (bool(row[0]), bool(row[1]))


# Bestellrunden

ROUND_LABELS = {"name": "Name", "closes_at": "Frist", "products": "Produkte"}


def _round_state(item: OrderRound) -> dict[str, Any]:
    return {
        "name": item.name,
        "closes_at": timezone.localtime(item.closes_at).strftime("%d.%m.%Y %H:%M"),
        "products": sorted(product.name for product in item.products.all()),
    }


def _log_round(item: OrderRound, action: str, verb: str, *, by: Any, changes: dict[str, Any] | None = None) -> None:
    audit.log(
        Area.SHOP,
        action,
        f"Bestellrunde „{item.name}“ {owner_name(item.department)} {verb}",
        actor=by,
        changes=changes,
    )


def _minute(value: datetime) -> datetime:
    """Das Formular kennt nur Minuten."""
    return value.replace(second=0, microsecond=0)


@transaction.atomic
def save_round(round: OrderRound, product_ids: Iterable[int], *, by: Any) -> OrderRound:
    """Bestellrunde anlegen bzw. ändern. Produkte: aktive des Eigentümers (schon enthaltene dürfen bleiben). Bei
    geschlossenen Runden ändert sich nur der Name; Frist und Auswahl erst nach ``reopen_round``."""
    round.name = round.name.strip()
    if not round.name:
        raise ValidationError("Gib der Bestellrunde einen Namen.")
    stored = OrderRound.objects.get(pk=round.pk) if round.pk else None
    before = _round_state(stored) if stored else {}
    current = set(stored.products.values_list("pk", flat=True)) if stored else set()
    ids = set(product_ids)
    if not ids:
        raise ValidationError("Wähle mindestens ein Produkt aus.")
    deadline_changed = stored is None or _minute(round.closes_at) != _minute(stored.closes_at)
    if stored is not None and not stored.is_open:
        if deadline_changed or ids != current:
            raise ValidationError(
                "Die Bestellrunde ist geschlossen. Öffne sie wieder, um Frist oder Produkte zu ändern."
            )
    elif deadline_changed and round.closes_at <= timezone.now():
        raise ValidationError(FUTURE_DEADLINE)
    products = Product.objects.filter(pk__in=ids, department=round.department).filter(
        Q(is_active=True) | Q(pk__in=current)
    )
    if len(products) != len(ids):
        raise ValidationError("Ein Produkt gehört nicht zu diesem Shop oder ist inaktiv.")
    if stored is not None and not deadline_changed:
        round.closes_at = stored.closes_at
    if stored is None:
        round.save()
    else:
        # ``closed_at`` bleibt unberührt (Job und Schließen können gleichzeitig laufen).
        round.save(update_fields=["name", "closes_at"])
    round.products.set(products)
    changes = audit.diff(before, _round_state(round), ROUND_LABELS)
    if stored is None:
        _log_round(round, "round_add", "angelegt", by=by, changes=changes)
        notices.round_opened(round, by=by)
    elif changes:
        _log_round(round, "round_change", "geändert", by=by, changes=changes)
    return round


@transaction.atomic
def close_round(round: OrderRound, *, by: Any) -> bool:
    """Runde schließen (``by=None``: nach Ablauf der Frist); ``False``, wenn sie schon geschlossen war."""
    current = OrderRound.objects.select_related("department").get(pk=round.pk)
    if current.closed_at:
        return False
    current.closed_at = round.closed_at = timezone.now()
    current.save(update_fields=["closed_at"])
    _log_round(current, "round_close", "geschlossen", by=by)
    return True


def close_due_rounds_job() -> None:
    close_due_rounds()


def close_due_rounds() -> int:
    """Abgelaufene Bestellrunden schließen; Anzahl der geschlossenen."""
    due = OrderRound.objects.filter(closed_at__isnull=True, closes_at__lte=timezone.now())
    return sum(close_round(item, by=None) for item in list(due))


def has_ordered(round: OrderRound) -> bool:
    """Ob für einen Partner-Shop der Runde „beim Partner-Shop bestellt“ gesetzt ist."""
    return Shipment.objects.filter(order__round=round, ordered_at__isnull=False).exists()


@transaction.atomic
def reopen_round(round: OrderRound, *, by: Any, closes_at: datetime | None = None) -> None:
    """Geschlossene Runde wieder öffnen, nur solange nichts beim Partner-Shop bestellt ist; ist die Frist abgelaufen,
    braucht es eine neue (``closes_at``)."""
    current = OrderRound.objects.select_related("department").get(pk=round.pk)
    if current.is_open:
        return
    if has_ordered(current):
        raise ValidationError(
            "Für diese Runde ist schon beim Partner-Shop bestellt. Sie lässt sich nicht wieder öffnen."
        )
    deadline = closes_at or current.closes_at
    if deadline <= timezone.now():
        raise ValidationError("Setze eine neue Frist in der Zukunft.")
    before = _round_state(current)
    current.closes_at, current.closed_at = deadline, None
    current.save(update_fields=["closes_at", "closed_at"])
    round.closes_at, round.closed_at = deadline, None
    _log_round(
        current,
        "round_reopen",
        "wieder geöffnet",
        by=by,
        changes=audit.diff(before, _round_state(current), ROUND_LABELS),
    )
