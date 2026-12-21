"""Konsistente Schnappschüsse der SQLite-Datenbank für das Backup des Datenverzeichnisses.

- Nächtlich (und mit ``backup_db`` sofort): ``portal-JJJJ-MM-TT.sqlite3``, aufbewahrt ``PORTAL_BACKUP_KEEP_DAYS`` Tage.
- Vor Migrationen beim Containerstart: ``portal-vor-migration-<Zeitpunkt>-<Version>.sqlite3``, nur wenn Migrationen
  offen sind. Es fällt weg, sobald danach ein reguläres Backup geschrieben wurde – das Portal lief dann mit der neuen
  Version, die Migration ist offenbar gelungen.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

log = logging.getLogger(__name__)


def backup_path(day: date) -> Path:
    return Path(settings.BACKUP_DIR) / f"portal-{day.isoformat()}.sqlite3"


PRE_MIGRATION = "portal-vor-migration-"


def _write(target: Path) -> Path:
    """Schreibt einen Schnappschuss über die Backup-API von SQLite (auch bei laufendem Betrieb konsistent)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    connection.ensure_connection()
    source = connection.connection
    with sqlite3.connect(tmp) as dest:
        source.backup(dest)
    dest.close()
    tmp.replace(target)
    log.info("Datenbank-Backup geschrieben: %s", target)
    return target


def create_backup(day: date | None = None) -> Path:
    """Reguläres Backup des Tages; räumt alte und die durch dieses Backup überholten Vor-Migration-Backups auf."""
    day = day or date.today()
    target = _write(backup_path(day))
    prune_backups(day)
    prune_pre_migration(before=target.stat().st_mtime)
    return target


def pending_migrations() -> list[str]:
    """Offene Migrationen; leer auch bei einer frischen Datenbank (dann gibt es nichts zu sichern)."""
    executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
    if not executor.loader.applied_migrations:
        return []
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f"{migration.app_label}.{migration.name}" for migration, _ in plan]


def pre_migration_backup(now: datetime | None = None) -> Path | None:
    """Vor dem Migrieren beim Start: Backup nur, wenn Migrationen offen sind."""
    if not pending_migrations():
        return None
    stamp = timezone.localtime(now).strftime("%Y-%m-%dT%H%M%S")
    version = "".join(c if c.isalnum() or c in ".-" else "-" for c in settings.VERSION)
    return _write(Path(settings.BACKUP_DIR) / f"{PRE_MIGRATION}{stamp}-{version}.sqlite3")


def prune_pre_migration(before: float) -> int:
    """Vor-Migration-Backups, die älter sind als ein danach geschriebenes reguläres Backup, löschen."""
    removed = 0
    for file in Path(settings.BACKUP_DIR).glob(f"{PRE_MIGRATION}*.sqlite3"):
        if file.stat().st_mtime < before:
            file.unlink()
            log.info("Backup vor Migration entfernt, ein neueres liegt vor: %s", file.name)
            removed += 1
    return removed


def prune_backups(today: date | None = None) -> None:
    cutoff = (today or date.today()) - timedelta(days=settings.BACKUP_KEEP_DAYS)
    for file in Path(settings.BACKUP_DIR).glob("portal-*.sqlite3"):
        if file.name.startswith(PRE_MIGRATION):
            continue
        try:
            day = date.fromisoformat(file.stem.removeprefix("portal-"))
        except ValueError:
            continue
        if day < cutoff:
            file.unlink()
