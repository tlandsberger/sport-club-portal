"""Bilder der Produkte: Prüfen, Speichern, Ausliefern (wie ``events.attachments``).

- **Prüfen:** Endung (JPG, JPEG, PNG, WebP) und Größe (höchstens 5 MB), nicht der Inhalt. Deshalb kommt der
  Content-Type aus der Endung, mit ``nosniff`` und eigener, enger Content-Security-Policy.
- **Speicher:** ``MEDIA_ROOT/shop/<Produkt>/<Zufall>.<Endung>`` (``models.image_path``). Es gibt keine ``MEDIA_URL``;
  ausgeliefert wird nur über ``response`` nach der Rechteprüfung der View. Die Datei verschwindet mit dem Produkt bzw.
  beim Ersetzen (nach dem Commit).
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404

from .models import Product

CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
ALLOWED = set(CONTENT_TYPES)
MAX_BYTES = 5 * 1024 * 1024
POLICY = "default-src 'none'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; img-src 'self'; " + (
    "style-src 'unsafe-inline'; sandbox"
)


def suffix_of(name: str) -> str:
    return PurePosixPath(str(name or "").replace("\\", "/").rsplit("/", 1)[-1]).suffix.lower()


def check(upload: Any) -> None:
    """``ValidationError`` bei falscher Endung, leerer oder zu großer Datei."""
    if suffix_of(upload.name) not in ALLOWED:
        raise ValidationError("Erlaubt sind nur Bilder als JPG, PNG oder WebP.")
    if not upload.size:
        raise ValidationError("Die Datei ist leer.")
    if upload.size > MAX_BYTES:
        raise ValidationError("Das Bild ist zu groß (höchstens 5 MB).")


def store(product: Product, upload: Any) -> None:
    """Geprüftes Bild am gespeicherten Produkt ablegen; ein altes Bild verschwindet nach dem Commit."""
    check(upload)
    old = product.image.name
    product.image.save(f"bild{suffix_of(upload.name)}", upload, save=False)
    try:
        product.save(update_fields=["image"])
    except Exception:
        product.image.delete(save=False)
        raise
    if old:
        _delete_later(product, old)


def clear(product: Product) -> None:
    old = product.image.name
    if not old:
        return
    product.image = ""
    product.save(update_fields=["image"])
    _delete_later(product, old)


def _delete_later(product: Product, name: str) -> None:
    storage = product.image.storage
    transaction.on_commit(lambda: storage.delete(name), robust=True)


def remove_file(sender: Any, instance: Product, **kwargs: Any) -> None:
    """``post_delete``: Bild nach dem Commit entfernen (bei Abbruch bleibt es)."""
    if instance.image.name:
        _delete_later(instance, instance.image.name)


def response(product: Product) -> FileResponse:
    """Bild im Browser anzeigen, mit eigener Richtlinie, ``nosniff`` und ohne Zwischenspeichern. Fehlt es, 404."""
    if not product.image:
        raise Http404
    suffix = suffix_of(product.image.name)
    if suffix not in ALLOWED:
        raise Http404
    try:
        handle = product.image.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    result = FileResponse(handle, filename=f"produkt-{product.pk}{suffix}", content_type=CONTENT_TYPES[suffix])
    result["Content-Security-Policy"] = POLICY
    result["X-Content-Type-Options"] = "nosniff"
    result["Cache-Control"] = "private, no-store"
    return result
