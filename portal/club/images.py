"""Hochgeladene Bilder (Logos, App-Icon, Piktogramme) prüfen und neu kodieren.

Angenommen werden nur Rasterbilder (PNG, JPEG, WebP). Pillow öffnet sie, das Portal speichert sie neu als PNG: Das
entfernt Metadaten und alles, was kein Bild ist. SVG wird nicht angenommen – Neukodieren ist sicherer als Bereinigen.
"""

from __future__ import annotations

import warnings
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import UploadedFile
from PIL import Image, ImageOps

ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP"}
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000

# Name → Kantenlänge; die Motive für Favicon und App-Icons, erzeugt aus dem App-Icon des Vereins.
ICON_SIZES = {
    "favicon-32.png": 32,
    "apple-touch-icon.png": 180,
    "icon-192.png": 192,
    "icon-512.png": 512,
    "icon-maskable-512.png": 512,
}
ICON_NAMES = tuple(ICON_SIZES)

INVALID = "Bitte lade ein Bild als PNG, JPEG oder WebP hoch."


def _open(data: bytes) -> Image.Image:
    """Bild öffnen und vollständig dekodieren; alles andere als PNG/JPEG/WebP → ``ValidationError``."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(BytesIO(data))
            if image.format not in ALLOWED_FORMATS:
                raise ValidationError(INVALID)
            if image.width * image.height > MAX_PIXELS:
                raise ValidationError("Das Bild hat zu viele Pixel.")
            image.load()
    except ValidationError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValidationError(INVALID) from error
    return image


def _clean(image: Image.Image) -> Image.Image:
    """Drehung aus den EXIF-Daten anwenden, nur Farbwerte behalten (RGB oder RGBA)."""
    image = ImageOps.exif_transpose(image) or image
    has_alpha = image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)
    return image.convert("RGBA" if has_alpha else "RGB")


def _png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def normalize_upload(file: UploadedFile, *, max_px: int = 1024) -> ContentFile:
    """Prüft das hochgeladene Bild, verkleinert es auf höchstens ``max_px`` Kantenlänge und liefert es als PNG."""
    if file.size is not None and file.size > MAX_BYTES:
        raise ValidationError("Die Datei ist zu groß (höchstens 5 MB).")
    file.seek(0)
    data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValidationError("Die Datei ist zu groß (höchstens 5 MB).")
    image = _clean(_open(data))
    image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    return ContentFile(_png(image), name="bild.png")


def _square(image: Image.Image, size: int, *, scale: float = 1.0, background: tuple | None = None) -> Image.Image:
    """Motiv mittig in ein Quadrat ``size`` × ``size``, auf ``scale`` der Kantenlänge; Rand transparent oder
    ``background``."""
    canvas = Image.new("RGBA", (size, size), background or (0, 0, 0, 0))
    motif = image.copy()
    box = max(1, round(size * scale))
    motif.thumbnail((box, box), Image.Resampling.LANCZOS)
    if motif.width < box and motif.height < box:  # kleine Vorlagen hochskalieren
        factor = box / max(motif.width, motif.height)
        motif = motif.resize((max(1, round(motif.width * factor)), max(1, round(motif.height * factor))))
    offset = ((size - motif.width) // 2, (size - motif.height) // 2)
    canvas.alpha_composite(motif, offset)
    return canvas if background is None else canvas.convert("RGB")


def make_icons(source: bytes) -> dict[str, bytes]:
    """Favicon und App-Icons aus dem (quadratischen) App-Icon. Das maskierbare Icon zeigt das Motiv auf 80 % mit
    weißem Rand, das Apple-Icon hat einen weißen Hintergrund (iOS füllt Transparenz sonst schwarz)."""
    image = _clean(_open(source)).convert("RGBA")
    white = (255, 255, 255, 255)
    icons = {}
    for name, size in ICON_SIZES.items():
        if name == "icon-maskable-512.png":
            icon = _square(image, size, scale=0.8, background=white)
        elif name == "apple-touch-icon.png":
            icon = _square(image, size, background=white)
        else:
            icon = _square(image, size)
        icons[name] = _png(icon)
    return icons
