"""VAPID-Schlüssel: Variablen haben Vorrang, sonst einmalig erzeugt und in der Datenbank gespeichert."""

from __future__ import annotations

import base64

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from portal.accounts.tests.factories import make_user
from portal.notifications import services
from portal.notifications.models import VapidKeys
from portal.notifications.templatetags.notifications import push_notification_settings

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def no_env(settings):
    settings.VAPID_PUBLIC_KEY = ""
    settings.VAPID_PRIVATE_KEY = ""
    services.reset_vapid_cache()
    yield
    services.reset_vapid_cache()


def decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def test_vapid_generated_once():
    public, private = services.vapid_keys()
    assert VapidKeys.objects.count() == 1
    services.reset_vapid_cache()
    assert services.vapid_keys() == (public, private)
    assert VapidKeys.objects.count() == 1
    # gültiges Paar im Format von generate_vapid_keys
    assert len(decode(public)) == 65 and len(decode(private)) == 32
    key = ec.derive_private_key(int.from_bytes(decode(private), "big"), ec.SECP256R1())
    assert key.public_key().public_numbers().x.to_bytes(32, "big") == decode(public)[1:33]


def test_vapid_env_wins(settings):
    settings.VAPID_PUBLIC_KEY = "public"
    settings.VAPID_PRIVATE_KEY = "private"
    assert services.vapid_keys() == ("public", "private")
    assert not VapidKeys.objects.exists()


def test_vapid_half_env_ignored(settings):
    settings.VAPID_PUBLIC_KEY = "public"
    public, _ = services.vapid_keys()
    assert public != "public" and VapidKeys.objects.count() == 1


def test_push_enabled_without_env():
    assert services.push_notifications_enabled()
    public, _ = services.vapid_keys()
    user = make_user("eltern@example.org")
    assert push_notification_settings({}, user)["public_key"] == public
