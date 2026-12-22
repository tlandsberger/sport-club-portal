"""Schnellzugang per Code und QR-Code (Spec 6.12).

Ein Code gehört zu genau einer Veranstaltung oder einem Termin und entsteht beim ersten Anzeigen. Er gibt keine Rechte:
``resolve`` führt nur weiter, wenn der Benutzer das Ziel sieht (``visibility``); unbekannte und nicht sichtbare Codes
sind nicht zu unterscheiden. Codes sind keine personenbezogenen Daten (ohne Protokoll).
"""

from __future__ import annotations

import re
import secrets
from io import BytesIO
from typing import Any

import segno
from django.conf import settings
from django.db import IntegrityError, transaction
from django.urls import reverse

from . import visibility
from .models import QUICK_CODE_ALPHABET, QUICK_CODE_LENGTH, Event, Occurrence, QuickLink

ALPHABET = QUICK_CODE_ALPHABET
ATTEMPTS = 20
IMAGE_TYPES = {"svg": "image/svg+xml", "png": "image/png"}

_IGNORED = re.compile(r"[\s\-\u2010-\u2015]")  # Leerzeichen, Binde- und Gedankenstriche


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(QUICK_CODE_LENGTH))


def code_for(target: Event | Occurrence) -> str:
    """Code des Ziels; beim ersten Aufruf erzeugt. Ist ein gewürfelter Code vergeben, wird neu gewürfelt."""
    fields: dict[str, Any] = {"event": target} if isinstance(target, Event) else {"occurrence": target}
    for _ in range(ATTEMPTS):
        found = QuickLink.objects.filter(**fields).values_list("code", flat=True).first()
        if found is not None:
            return found
        try:
            with transaction.atomic():
                return QuickLink.objects.create(code=new_code(), **fields).code
        except IntegrityError:  # Code vergeben oder gleichzeitig angelegt
            continue
    raise RuntimeError("Kein freier Code für den Schnellzugang gefunden.")


def normalize(raw: str) -> str:
    """Eingabe vereinheitlichen: Groß-/Kleinschreibung, Leerzeichen und Bindestriche sind egal."""
    return _IGNORED.sub("", raw).upper()


def resolve(user: Any, code: str) -> str | None:
    """Ziel-URL des Codes, wenn der Benutzer es sieht, sonst ``None``."""
    link = QuickLink.objects.filter(code=normalize(code)).select_related("occurrence").first()
    if link is None:
        return None
    if link.occurrence is not None:
        if not visibility.can_view_occurrence(user, link.occurrence):
            return None
        return reverse("occurrence_detail", args=[link.occurrence.pk])
    if not visibility.visible_events(user).filter(quick_link=link).exists():
        return None
    return f"{reverse('agenda')}?veranstaltung={link.event_id}"


def link_url(code: str) -> str:
    """Absoluter Quick-Link (``PORTAL_BASE_URL``), Inhalt des QR-Codes."""
    return f"{settings.BASE_URL}{reverse('quick_link', args=[code])}"


def qr_image(code: str, kind: str) -> bytes:
    """QR-Code schwarz auf weiß als ``svg`` oder ``png``."""
    buffer = BytesIO()
    segno.make(link_url(code), error="m").save(buffer, kind=kind, scale=8, border=4, dark="black", light="white")
    return buffer.getvalue()
