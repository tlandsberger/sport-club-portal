"""Verschlüsselung mit dem Geheimschlüssel des Portals (ADR 0019): SMTP-Passwort, Bankdaten.

Der Schlüssel ist aus ``SECRET_KEY`` abgeleitet. Die Ableitung (samt der historischen Vorsilbe aus ``club.models``)
bleibt unverändert, damit vorher gespeicherte Werte lesbar bleiben. Wechselt der Geheimschlüssel, lässt sich nichts
mehr entschlüsseln: ``decrypt`` meldet das mit ``DecryptError``, die Aufrufer zeigen dann einen Hinweis statt eines
Fehlers.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

# Historischer Name aus der Zeit, als nur das SMTP-Passwort verschlüsselt war; nicht ändern.
_SALT = b"portal-mail-settings:"


class DecryptError(ValueError):
    """Der Wert lässt sich nicht entschlüsseln (Geheimschlüssel gewechselt oder Wert beschädigt)."""


def _fernet() -> Fernet:
    digest = hashlib.sha256(_SALT + str(settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError) as problem:
        raise DecryptError("Der Wert lässt sich nicht entschlüsseln.") from problem
