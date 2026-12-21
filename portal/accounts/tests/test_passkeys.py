import base64
import json
import time
from types import SimpleNamespace
from uuid import UUID

import pytest
from allauth.mfa.models import Authenticator
from cryptography.hazmat.primitives.asymmetric import ec
from django.urls import reverse
from fido2.cose import ES256
from fido2.utils import sha256
from fido2.webauthn import Aaguid, AttestationObject, AttestedCredentialData, AuthenticatorData

from portal.accounts import passkeys, services
from portal.accounts.models import User
from portal.accounts.tests.factories import make_user
from portal.people.models import Person

GOOGLE = "ea9b8d66-4d01-1d21-3ce4-b6b48cb575d4"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile Safari"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"

pytestmark = pytest.mark.django_db


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def credential(aaguid: str | None) -> dict:
    """Antwort des Browsers beim Anlegen, wie sie ein Passwortmanager mit dieser Kennung schickt."""
    key = ES256.from_cryptography_key(ec.generate_private_key(ec.SECP256R1()).public_key())
    data = AttestedCredentialData.create(Aaguid(UUID(aaguid).bytes) if aaguid else Aaguid.NONE, b"credential-id", key)
    auth_data = AuthenticatorData.create(sha256(b"testserver"), 0x45, 0, data)
    attestation = AttestationObject.create("none", auth_data, {})
    client_data = json.dumps(
        {"type": "webauthn.create", "challenge": b64(b"challenge-1234"), "origin": "http://testserver"}
    ).encode()
    return {
        "id": b64(b"credential-id"),
        "rawId": b64(b"credential-id"),
        "type": "public-key",
        "response": {"clientDataJSON": b64(client_data), "attestationObject": b64(bytes(attestation))},
        "clientExtensionResults": {"credProps": {"rk": True}},
    }


def test_provider_from_aaguid():
    assert passkeys.aaguid_of(credential(GOOGLE)) == Aaguid(UUID(GOOGLE).bytes)
    assert passkeys.provider_name(passkeys.aaguid_of(credential(GOOGLE))) == "Google Passwortmanager"
    assert passkeys.provider_name("FBFC3007-154E-4ECC-8C0B-6E020557D7BD") == "Apple Passwörter"
    assert passkeys.provider_name(passkeys.aaguid_of(credential(None))) is None  # Browser schickt nur Nullen
    assert passkeys.provider_name("12345678-1234-1234-1234-123456789012") is None
    assert passkeys.aaguid_of({"kaputt": True}) is None


def test_suggest_name_is_unique_per_user():
    assert passkeys.suggest_name("1Password", IPHONE, set()) == "1Password"
    assert passkeys.suggest_name("1Password", IPHONE, {"1Password"}) == "1Password (iPhone)"
    assert passkeys.suggest_name("1Password", IPHONE, {"1Password", "1Password (iPhone)"}) == "1Password (iPhone) 2"
    assert passkeys.suggest_name(None, WINDOWS, set()) == "Passkey auf Windows"
    assert passkeys.suggest_name(None, "curl/8", {"Passkey"}) == "Passkey 2"


def test_add_passkey_after_invitation_then_name_it(client, monkeypatch):
    """Erst einrichten, dann den vorgeschlagenen Namen bestätigen oder überschreiben; danach zurück zur Einrichtung."""
    monkeypatch.setattr(
        "allauth.mfa.webauthn.internal.auth.complete_registration",
        lambda credential: SimpleNamespace(is_user_verified=lambda: True),
    )
    invitation = services.invite(Person.objects.create(first_name="Mia"), "mia@example.org", None)
    client.post(reverse("accept_invitation", args=[invitation.token]))
    setup = reverse("setup_login")

    page = client.get(reverse("mfa_add_webauthn") + f"?next={setup}").content.decode()
    assert 'name="name"' not in page and f'name="next" value="{setup}"' in page
    response = client.post(
        reverse("mfa_add_webauthn"),
        {"credential": json.dumps(credential(GOOGLE)), "passwordless": "on", "next": setup},
        HTTP_USER_AGENT=IPHONE,
    )
    passkey = Authenticator.objects.get(user=User.objects.get(email="mia@example.org"))
    assert passkey.wrap().name == "Google Passwortmanager"
    assert response.status_code == 302
    assert response.url.startswith(reverse("mfa_edit_webauthn", args=[passkey.pk]) + "?neu=1")

    page = client.get(response.url).content.decode()
    assert "Passkey eingerichtet" in page and 'value="Google Passwortmanager"' in page
    assert f'href="{setup}">Überspringen' in page
    response = client.post(response.url, {"name": "Mias Handy", "next": setup})
    assert response.status_code == 302 and response.url == setup
    passkey.refresh_from_db()
    assert passkey.wrap().name == "Mias Handy"
    assert "1 Passkey eingerichtet." in client.get(setup).content.decode()


def test_next_must_stay_on_the_portal(client):
    user = make_user("mia@example.org")
    client.force_login(user)
    session = client.session
    session["account_authentication_methods_user"] = str(user.pk)
    session["account_authentication_methods"] = [{"method": "password", "at": time.time(), "reauthenticated": True}]
    session.save()
    passkey = Authenticator.objects.create(
        user=user, type=Authenticator.Type.WEBAUTHN, data={"name": "Hauptschlüssel", "credential": credential(None)}
    )
    url = reverse("mfa_edit_webauthn", args=[passkey.pk])
    response = client.get(url + "?neu=1&next=https://boese.example/")
    assert response.status_code == 200, response.get("Location")
    page = response.content.decode()
    assert f'href="{reverse("security")}">Überspringen' in page
    response = client.post(url, {"name": "Laptop"})  # Umbenennen aus der Liste
    assert response.url == reverse("mfa_list_webauthn")
