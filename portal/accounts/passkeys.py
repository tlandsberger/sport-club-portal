"""Passkeys automatisch benennen: nach dem Passwortmanager, sonst nach dem Gerät.

Beim Anlegen schickt der Passwortmanager eine Kennung mit (AAGUID). Die Namen stammen aus einem festen Stand
(Dezember 2026) der Community-Liste https://github.com/passkeydeveloper/passkey-authenticator-aaguids und liegen im
Portal (``passkey_providers.json``); abgerufen wird nichts. Die Liste ist inzwischen eingefroren, maßgeblich ist
künftig der FIDO Convenience Metadata Service (C-MDS); der lokale Stand bleibt als Rückfall gültig. Fehlt die
Kennung (manche Browser schicken nur Nullen) oder ist sie unbekannt, heißt der Passkey nach dem Gerät aus dem
User-Agent. Der Name ist nur ein Vorschlag zum Überschreiben, keine Sicherheitsentscheidung.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any
from uuid import UUID

from allauth.mfa.models import Authenticator

DATA = Path(__file__).parent / "passkey_providers.json"

DEVICES = (  # Reihenfolge zählt: iPad und Android vor Mac und Linux
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("CrOS", "Chromebook"),
    ("Macintosh", "Mac"),
    ("Linux", "Linux"),
)


@cache
def providers() -> dict[str, str]:
    data: dict[str, str] = json.loads(DATA.read_text(encoding="utf-8"))
    return data


def provider_name(aaguid: Any) -> str | None:
    """Name des Passwortmanagers zur Kennung, ``None`` bei fehlender (nur Nullen) oder unbekannter Kennung."""
    if not aaguid:
        return None
    return providers().get(str(UUID(str(aaguid))).lower())


def device_name(user_agent: str) -> str | None:
    for marker, name in DEVICES:
        if marker in user_agent:
            return name
    return None


def suggest_name(provider: str | None, user_agent: str, taken: set[str]) -> str:
    """Vorschlag für den Namen, eindeutig unter den vorhandenen Passkeys des Benutzers.

    „1Password“; gibt es den schon, „1Password (iPhone)“; ohne bekannten Passwortmanager „Passkey auf iPhone“.
    """
    device = device_name(user_agent)
    if provider:
        candidates = [provider] + ([f"{provider} ({device})"] if device else [])
    else:
        candidates = [f"Passkey auf {device}" if device else "Passkey"]
    for candidate in candidates:
        if candidate not in taken:
            return candidate
    base, number = candidates[-1], 2
    while f"{base} {number}" in taken:
        number += 1
    return f"{base} {number}"


def taken_names(user: Any, exclude: int | None = None) -> set[str]:
    rows = Authenticator.objects.filter(user=user, type=Authenticator.Type.WEBAUTHN).exclude(pk=exclude)
    return {str(row.data.get("name", "")) for row in rows}


def aaguid_of(credential: dict[str, Any]) -> Any:
    """Kennung des Passwortmanagers aus der Antwort des Browsers beim Anlegen (``None``, wenn sie fehlt)."""
    from allauth.mfa.webauthn.internal import auth

    try:
        data = auth.parse_registration_response(credential).response.attestation_object.auth_data.credential_data
    except Exception:
        return None
    return data.aaguid if data else None
