"""Gemeinsame Verschlüsselung mit dem Geheimschlüssel des Portals (``portal.core.crypto``)."""

from __future__ import annotations

import base64
import hashlib

import pytest
from cryptography.fernet import Fernet
from django.conf import settings

from portal.club.models import MailSettings
from portal.core import crypto


def _legacy_token(raw: str) -> str:
    """So hat ``club.models._fernet`` vor ``core.crypto`` verschlüsselt."""
    digest = hashlib.sha256(b"portal-mail-settings:" + str(settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest)).encrypt(raw.encode()).decode()


@pytest.mark.django_db
def test_crypto_roundtrip_and_club_password_unchanged():
    token = crypto.encrypt("DE89 3704 0044 0532 0130 00")
    assert "3704" not in token
    assert crypto.decrypt(token) == "DE89 3704 0044 0532 0130 00"
    # Vor der Umstellung gespeicherte SMTP-Passwörter bleiben lesbar.
    legacy = _legacy_token("geheim")
    assert crypto.decrypt(legacy) == "geheim"
    mail = MailSettings.load()
    mail.password_encrypted = legacy
    mail.save()
    assert MailSettings.load().get_password() == "geheim"
    mail.set_password("neu")
    assert crypto.decrypt(mail.password_encrypted) == "neu"
    assert mail.get_password() == "neu"


def test_decrypt_with_other_key_fails_cleanly(settings):
    token = crypto.encrypt("geheim")
    settings.SECRET_KEY = "ein-anderer-schluessel-" + "x" * 40
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(token)
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt("kein-token")


@pytest.mark.django_db
def test_mail_password_unreadable_after_key_change(settings):
    mail = MailSettings.load()
    mail.set_password("geheim")
    settings.SECRET_KEY = "ein-anderer-schluessel-" + "x" * 40
    assert mail.get_password() is None
