import sqlite3
from datetime import date, timedelta

import pytest
from django.urls import reverse

from portal.accounts.tests.factories import make_user
from portal.core import backup
from portal.people.models import RoleKind
from portal.people.services import assign_role

pytestmark = pytest.mark.django_db


def test_healthz(client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200 and response.content == b"ok"


def test_healthz_via_localhost_even_with_public_allowed_hosts(client, settings) -> None:
    # Der Docker-Healthcheck im Image ruft 127.0.0.1 auf, auch wenn nur die öffentliche Domain konfiguriert ist.
    assert "127.0.0.1" in settings.ALLOWED_HOSTS
    assert client.get("/healthz", HTTP_HOST="127.0.0.1:8000").status_code == 200


def test_security_headers(client) -> None:
    response = client.get(reverse("offline"))
    csp = response["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"


def test_home_requires_login(client) -> None:
    response = client.get(reverse("home"))
    assert response.status_code == 302


def test_home_lists_start_and_hides_technical_menu_for_normal_users(client) -> None:
    user = make_user("mia@example.org", password="x")
    client.force_login(user)
    page = client.get(reverse("home")).content.decode()
    assert "Hallo Mia" in page
    assert reverse("admin:index") not in page
    # Das Menü „Technik“ folgt der Rolle Vereinsadministrator, nicht dem Flag allein.
    user.is_staff = True
    user.save()
    assert reverse("admin:index") not in client.get(reverse("home")).content.decode()
    assign_role(user.person, RoleKind.CLUB_ADMIN, None, by=None)
    assert reverse("admin:index") in client.get(reverse("club_settings")).content.decode()


def test_components_page_only_for_club_admins(client) -> None:
    assert client.get(reverse("components")).status_code == 302
    user = make_user("mia@example.org", password="x")
    client.force_login(user)
    assert client.get(reverse("components")).status_code == 403
    user.is_staff = True
    user.save()
    assert client.get(reverse("components")).status_code == 403
    assign_role(user.person, RoleKind.CLUB_ADMIN, None, by=None)
    assert client.get(reverse("components")).status_code == 200


def test_manifest_uses_club_name(client) -> None:
    import json

    manifest = json.loads(client.get("/manifest.webmanifest").content)
    assert manifest["name"] == "Mein Verein" and manifest["display"] == "standalone"


def test_pwa_files(client) -> None:
    manifest = client.get("/manifest.webmanifest")
    assert manifest["Content-Type"] == "application/manifest+json"
    assert '"display": "standalone"' in manifest.content.decode()
    worker = client.get("/sw.js")
    assert worker["Content-Type"] == "text/javascript"
    assert worker["Service-Worker-Allowed"] == "/"
    assert "showNotification" in worker.content.decode()  # empfängt Push-Benachrichtigungen


def test_service_worker_uses_app_icon_for_notifications(client, png_bytes, django_capture_on_commit_callbacks) -> None:
    from django.core.files.base import ContentFile

    from portal.club.branding import set_app_icon
    from portal.club.models import Club

    assert "const ICONS = {};" in client.get("/sw.js").content.decode()
    with django_capture_on_commit_callbacks(execute=True):
        set_app_icon(Club.load(), ContentFile(png_bytes, name="x.png"))
    version = Club.load().branding_version
    worker = client.get("/sw.js").content.decode()
    assert f'"icon": "/branding/icons/icon-192.png?v={version}"' in worker
    assert f'"round": "/branding/icons/icon-maskable-512.png?v={version}"' in worker


@pytest.mark.django_db(transaction=True)
def test_backup_writes_consistent_copy_and_prunes(settings) -> None:
    make_user("mia@example.org")
    today = date(2026, 11, 14)
    old = backup.backup_path(today - timedelta(days=settings.BACKUP_KEEP_DAYS + 1))
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"alt")
    path = backup.create_backup(today)
    assert path.name == "portal-2026-11-14.sqlite3"
    assert not old.exists()
    with sqlite3.connect(path) as copy:
        count = copy.execute("SELECT COUNT(*) FROM accounts_user").fetchone()[0]
    assert count >= 1


@pytest.mark.django_db(transaction=True)
def test_backup_before_migration_only_when_pending_and_removed_by_next_backup(settings, monkeypatch) -> None:
    """Backup vor offenen Migrationen; das nächste reguläre Backup räumt es weg."""
    import os

    settings.VERSION = "1.4.0"
    assert backup.pending_migrations() == []  # Testdatenbank ist migriert
    assert backup.pre_migration_backup() is None
    monkeypatch.setattr(backup, "pending_migrations", lambda: ["core.0002_neu"])
    path = backup.pre_migration_backup()
    assert path and path.name.startswith("portal-vor-migration-") and path.name.endswith("-1.4.0.sqlite3")
    with sqlite3.connect(path) as copy:
        assert copy.execute("SELECT COUNT(*) FROM django_migrations").fetchone()[0] > 0
    # bleibt beim Aufräumen nach Alter unangetastet (kein Datum im Namen)
    backup.prune_backups(date(2099, 1, 1))
    assert path.exists()
    # Ein späteres reguläres Backup zeigt: die neue Version lief, das Vor-Migration-Backup kann weg
    os.utime(path, (path.stat().st_mtime - 60, path.stat().st_mtime - 60))
    backup.create_backup(date(2026, 12, 8))
    assert not path.exists()


def test_footer_shows_version_with_link_to_release_notes(client, settings) -> None:
    settings.VERSION = "0.2.0"
    page = client.get(reverse("offline")).content.decode()
    assert "Version 0.2.0" in page
    assert "https://github.com/tlandsberger/sport-club-portal/releases/tag/v0.2.0" in page


def test_main_version_links_to_commit(client, settings) -> None:
    settings.VERSION = "main-ab12cd3"
    page = client.get(reverse("offline")).content.decode()
    assert "Version main-ab12cd3" in page
    assert 'href="https://github.com/tlandsberger/sport-club-portal/commit/ab12cd3"' in page


def test_development_version_links_to_release_overview(client, settings) -> None:
    settings.VERSION = "dev"
    page = client.get(reverse("offline")).content.decode()
    assert "Version dev" in page
    assert 'href="https://github.com/tlandsberger/sport-club-portal/releases"' in page
