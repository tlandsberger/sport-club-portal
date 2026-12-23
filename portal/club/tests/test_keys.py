"""Seite „Verein“ → „Schlüssel“: Geheimschlüssel exportieren und importieren (Spec 2026-12-23)."""

from __future__ import annotations

import stat
import time

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from portal.club import services
from portal.core.models import AuditEntry

pytestmark = pytest.mark.django_db

OLD = "alt-" + "a" * 60
NEW = "neu-" + "b" * 60
PAGE = "club_keys"
EXPORT = "club_keys_export"
PENDING = "Ein neuer Schlüssel ist hinterlegt und gilt nach dem nächsten Neustart."
RESTART = "Starte das Portal neu, damit der Schlüssel gilt. Alle werden dabei abgemeldet."


@pytest.fixture
def key_file(settings, tmp_path):
    """Schlüssel aus der Datei im Datenverzeichnis, wie im Betrieb ohne Variable."""
    path = tmp_path / "secret_key"
    path.write_text(OLD)
    path.chmod(0o600)
    settings.SECRET_KEY = OLD
    settings.SECRET_KEY_SOURCE = "file"
    settings.SECRET_KEY_FILE = path
    return path


def reauthenticate(client, user):
    """Wie nach „Erneut anmelden“ bei allauth."""
    session = client.session
    session["account_authentication_methods_user"] = str(user.pk)
    session["account_authentication_methods"] = [{"method": "password", "at": time.time(), "reauthenticated": True}]
    session.save()
    return client


@pytest.fixture
def admin_client(users, client_for, key_file):
    return reauthenticate(client_for("club_admin"), users["club_admin"])


def test_keys_page_rights(users, client_for, key_file):
    for name in ("club_head", "turnen_admin", "turnen_head", "trainer", "parent"):
        client = reauthenticate(client_for(name), users[name])
        assert client.get(reverse(PAGE)).status_code == 403, name
        assert client.post(reverse(EXPORT)).status_code == 403, name
        assert client.post(reverse(PAGE), {"key": NEW}).status_code == 403, name
    # Auch ohne erneute Anmeldung kein Umweg über „Erneut anmelden“: zuerst 403.
    assert client_for("club_head").get(reverse(PAGE)).status_code == 403
    assert key_file.read_text() == OLD
    # Ohne Anmeldung: zur Anmeldung.
    from django.test import Client

    response = Client().get(reverse(PAGE))
    assert response.status_code == 302 and reverse("account_login") in response["Location"]
    # Vereinsadministrator nach erneuter Anmeldung; Reiter nur für ihn.
    response = reauthenticate(client_for("club_admin"), users["club_admin"]).get(reverse(PAGE))
    assert response.status_code == 200
    assert f'href="{reverse(PAGE)}"' in response.text
    assert f'href="{reverse(PAGE)}"' not in client_for("club_head").get(reverse("club_settings")).text


def test_keys_page_requires_reauthentication(users, client_for, key_file):
    client = client_for("club_admin")
    response = client.get(reverse(PAGE))
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("account_reauthenticate"))
    assert f"next={reverse(PAGE)}" in response["Location"].replace("%2F", "/")
    # POST ohne frische Anmeldung: nichts passiert, und der Inhalt landet nicht in der Sitzung.
    response = client.post(reverse(PAGE), {"key": NEW})
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("account_reauthenticate"))
    assert NEW not in str(dict(client.session))
    assert key_file.read_text() == OLD
    response = client.post(reverse(EXPORT))
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    assert not AuditEntry.objects.filter(action__startswith="secret_key").exists()
    # Die erneute Anmeldung läuft ab.
    session = client.session
    session["account_authentication_methods_user"] = str(users["club_admin"].pk)
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time() - 3600, "reauthenticated": True}
    ]
    session.save()
    assert client.get(reverse(PAGE)).status_code == 302
    assert reauthenticate(client, users["club_admin"]).get(reverse(PAGE)).status_code == 200


def test_page_shows_source_never_key(admin_client):
    page = admin_client.get(reverse(PAGE)).text
    assert "Datei im Datenverzeichnis" in page
    assert OLD not in page
    assert PENDING not in page
    assert "Bewahre die Datei sicher und getrennt von den Backups auf." in page


def test_export_download(admin_client):
    assert admin_client.get(reverse(EXPORT)).status_code == 405
    response = admin_client.post(reverse(EXPORT))
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    filename = f"secret-key-{timezone.localdate():%Y-%m-%d}.txt"
    assert response["Content-Disposition"] == f'attachment; filename="{filename}"'
    assert "no-store" in response["Cache-Control"]
    assert response.content.decode().strip() == OLD


@pytest.mark.parametrize(
    "value",
    ["", "zu-kurz", "a" * 30 + " " + "a" * 30, "a" * 30 + "\n" + "a" * 30, "a" * 201, "a" * 30 + "\x07" + "a" * 30],
)
def test_import_validation(admin_client, key_file, value):
    response = admin_client.post(reverse(PAGE), {"key": value})
    assert response.status_code == 200
    assert 'role="alert"' in response.text
    assert key_file.read_text() == OLD
    assert not key_file.with_name("secret_key.bak").exists()
    assert not AuditEntry.objects.filter(action="secret_key_import").exists()
    if value:
        assert value not in response.text


def test_import_needs_exactly_one_source(admin_client, key_file):
    upload = SimpleUploadedFile("secret-key.txt", NEW.encode(), content_type="text/plain")
    response = admin_client.post(reverse(PAGE), {"key": NEW, "file": upload})
    assert response.status_code == 200
    assert "Lade eine Datei hoch oder füge den Schlüssel ein, nicht beides." in response.text
    response = admin_client.post(reverse(PAGE), {})
    assert response.status_code == 200
    assert "Lade eine Datei hoch oder füge den Schlüssel ein." in response.text
    assert key_file.read_text() == OLD


def test_import_file_with_trailing_newline_and_binary(admin_client, key_file):
    upload = SimpleUploadedFile("secret-key.txt", b"\xff\xfe" + b"a" * 60, content_type="text/plain")
    response = admin_client.post(reverse(PAGE), {"file": upload})
    assert response.status_code == 200 and key_file.read_text() == OLD
    upload = SimpleUploadedFile("secret-key.txt", (NEW + "\n").encode(), content_type="text/plain")
    response = admin_client.post(reverse(PAGE), {"file": upload})
    assert response.status_code == 302
    assert key_file.read_text() == NEW


def test_import_writes_file_and_backup(admin_client, key_file):
    response = admin_client.post(reverse(PAGE), {"key": NEW + "\n"}, follow=True)
    assert response.redirect_chain[-1][0] == reverse(PAGE)
    assert RESTART in response.text
    assert PENDING in response.text
    assert NEW not in response.text and OLD not in response.text
    assert key_file.read_text() == NEW
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    backup = key_file.with_name("secret_key.bak")
    assert backup.read_text() == OLD
    # Der geladene Schlüssel gilt bis zum Neustart; der Hinweis bleibt.
    page = admin_client.get(reverse(PAGE)).text
    assert PENDING in page and RESTART not in page
    assert services.secret_key_pending()


def test_import_same_key_is_not_pending(admin_client, key_file, monkeypatch):
    calls = []
    monkeypatch.setattr("portal.core.restart.request_restart", lambda: calls.append(1) or True)
    response = admin_client.post(reverse(PAGE), {"key": OLD}, follow=True)
    assert "Dieser Schlüssel gilt bereits." in response.text
    assert RESTART not in response.text
    assert calls == []
    assert not AuditEntry.objects.filter(action="portal_restart").exists()
    assert key_file.read_text() == OLD
    assert not services.secret_key_pending()
    assert PENDING not in admin_client.get(reverse(PAGE)).text


def test_import_file_with_bom(admin_client, key_file):
    upload = SimpleUploadedFile("secret-key.txt", ("\ufeff" + NEW + "\r\n").encode(), content_type="text/plain")
    response = admin_client.post(reverse(PAGE), {"file": upload})
    assert response.status_code == 302
    assert key_file.read_text() == NEW


@pytest.mark.parametrize(
    ("source", "text"),
    [
        ("file", "Das Portal hat ihn beim ersten Start selbst erzeugt"),
        ("env", "Der Schlüssel kommt aus der Umgebungsvariable PORTAL_SECRET_KEY"),
        ("debug", "Im Entwicklungsmodus gilt ein fester Schlüssel"),
    ],
)
def test_intro_per_source(admin_client, settings, source, text):
    settings.SECRET_KEY_SOURCE = source
    assert text in admin_client.get(reverse(PAGE)).text


def test_intro_while_pending(admin_client, monkeypatch):
    monkeypatch.setattr("portal.core.restart.request_restart", lambda: False)
    admin_client.post(reverse(PAGE), {"key": NEW})
    page = admin_client.get(reverse(PAGE)).text
    assert "Ein importierter Schlüssel wartet auf den Neustart des Portals." in page
    assert "selbst erzeugt" not in page


def test_import_write_error(admin_client, key_file, monkeypatch):
    def fail(path, value):
        raise PermissionError("schreibgeschützt")

    monkeypatch.setattr("portal.core.secret_key.replace", fail)
    response = admin_client.post(reverse(PAGE), {"key": NEW})
    assert response.status_code == 200
    assert (
        "Der Schlüssel konnte nicht gespeichert werden. Prüfe, ob das Datenverzeichnis beschreibbar ist."
        in response.text
    )
    assert NEW not in response.text and str(key_file) not in response.text
    assert key_file.read_text() == OLD
    assert not AuditEntry.objects.filter(action="secret_key_import").exists()


@pytest.mark.parametrize(
    ("source", "label"),
    [("env", "Umgebungsvariable PORTAL_SECRET_KEY"), ("debug", "Entwicklungsmodus")],
)
def test_env_key_locks_page(admin_client, key_file, settings, source, label):
    settings.SECRET_KEY_SOURCE = source
    page = admin_client.get(reverse(PAGE))
    assert page.status_code == 200
    assert label in page.text
    assert OLD not in page.text
    assert reverse(EXPORT) not in page.text
    assert 'name="key"' not in page.text
    assert admin_client.post(reverse(EXPORT)).status_code == 403
    assert admin_client.post(reverse(PAGE), {"key": NEW}).status_code == 403
    assert key_file.read_text() == OLD
    assert not services.secret_key_pending()


def test_audit_without_key(admin_client, users):
    admin_client.post(reverse(EXPORT))
    admin_client.post(reverse(PAGE), {"key": NEW})
    entries = {entry.action: entry for entry in AuditEntry.objects.filter(action__startswith="secret_key")}
    assert entries["secret_key_export"].summary == "Geheimschlüssel exportiert"
    assert entries["secret_key_import"].summary == "Geheimschlüssel importiert (gilt nach Neustart)"
    for entry in entries.values():
        assert entry.area == "club"
        assert entry.actor == users["club_admin"]
        text = f"{entry.summary} {entry.changes}"
        assert OLD not in text and NEW not in text


def test_export_locked_while_import_pending(admin_client, key_file):
    admin_client.post(reverse(PAGE), {"key": NEW})
    page = admin_client.get(reverse(PAGE)).text
    assert "Starte das Portal zuerst neu, dann kannst du den neuen Schlüssel exportieren." in page
    assert reverse(EXPORT) not in page
    assert admin_client.post(reverse(EXPORT)).status_code == 403
    assert not AuditEntry.objects.filter(action="secret_key_export").exists()


RESTARTING = "Der Schlüssel ist gespeichert. Das Portal startet neu, melde dich gleich wieder an."


def test_import_restarts_under_gunicorn(admin_client, key_file, monkeypatch, django_capture_on_commit_callbacks):
    calls = []
    monkeypatch.setattr("portal.core.restart.request_restart", lambda: calls.append(1) or True)
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(reverse(PAGE), {"key": NEW}, follow=True)
    assert calls == [1]
    assert RESTARTING in response.text and RESTART not in response.text
    assert key_file.read_text() == NEW
    entry = AuditEntry.objects.get(action="portal_restart")
    assert entry.summary == "Neustart nach Import des Geheimschlüssels angefordert"
    assert NEW not in str(entry.changes)


def test_import_without_gunicorn_asks_for_restart(admin_client, key_file, monkeypatch):
    monkeypatch.setattr("portal.core.restart.request_restart", lambda: False)
    response = admin_client.post(reverse(PAGE), {"key": NEW}, follow=True)
    assert RESTART in response.text and RESTARTING not in response.text
    assert not AuditEntry.objects.filter(action="portal_restart").exists()
