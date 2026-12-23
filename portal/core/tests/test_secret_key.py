"""Geheimschlüssel: Variable hat Vorrang, sonst Datei im Datenverzeichnis, beim ersten Start erzeugt."""

from __future__ import annotations

import stat
import threading
from pathlib import Path

import pytest
from django.conf import settings

from portal.core import secret_key

VALID = "a" * 60


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_creates_file_with_mode_600(tmp_path):
    path = tmp_path / "secret_key"
    key = secret_key.load_or_create(path)
    assert len(key) >= secret_key.MIN_LENGTH
    assert path.read_text() == key
    assert mode(path) == 0o600
    assert secret_key.validate(key) == key


def test_reads_existing_file(tmp_path):
    path = tmp_path / "secret_key"
    path.write_text(VALID + "\n")
    assert secret_key.load_or_create(path) == VALID
    assert path.read_text() == VALID + "\n"


def test_broken_file_is_not_overwritten(tmp_path):
    path = tmp_path / "secret_key"
    path.write_text("zu kurz")
    with pytest.raises(secret_key.SecretKeyError) as error:
        secret_key.load_or_create(path)
    assert "zu kurz" not in str(error.value)
    assert path.read_text() == "zu kurz"


def test_unwritable_directory(tmp_path):
    # Eine Datei statt eines Verzeichnisses: scheitert auch mit Root-Rechten, anders als chmod.
    blocked = tmp_path / "keine-verzeichnis"
    blocked.write_text("")
    with pytest.raises(secret_key.SecretKeyError, match="nicht anlegen"):
        secret_key.load_or_create(blocked / "secret_key")


def test_abort_after_temp_file_leaves_no_key_file(tmp_path, monkeypatch):
    path = tmp_path / "secret_key"

    def abort(src, dst):
        raise KeyboardInterrupt  # Prozess bricht ab, nachdem die temporäre Datei geschrieben ist

    monkeypatch.setattr(secret_key.os, "link", abort)
    with pytest.raises(KeyboardInterrupt):
        secret_key.load_or_create(path)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.undo()
    key = secret_key.load_or_create(path)
    assert path.read_text() == key and mode(path) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["secret_key"]


def test_falls_back_without_hard_links(tmp_path, monkeypatch):
    path = tmp_path / "secret_key"

    def no_links(src, dst):
        raise PermissionError("Dateisystem ohne harte Links")

    monkeypatch.setattr(secret_key.os, "link", no_links)
    key = secret_key.load_or_create(path)
    assert path.read_text() == key and mode(path) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["secret_key"]


def start_together(path: Path, count: int) -> tuple[list[str], list[BaseException]]:
    """``count`` Starts gleichzeitig ohne Datei."""
    barrier = threading.Barrier(count)
    results: list[str] = []
    errors: list[BaseException] = []

    def start() -> None:
        barrier.wait()
        try:
            results.append(secret_key.load_or_create(path))
        except BaseException as error:
            errors.append(error)

    threads = [threading.Thread(target=start) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results, errors


def test_concurrent_create_yields_one_key(tmp_path):
    for round_ in range(5):
        path = tmp_path / f"secret_key_{round_}"
        results, errors = start_together(path, 8)
        assert not errors
        assert len(results) == 8 and len(set(results)) == 1
        assert path.read_text() == results[0]
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"secret_key_{i}" for i in range(5)]


def test_validate():
    assert secret_key.validate(VALID + "\n") == VALID
    for value in ("", "a" * 49, "a" * 201, "a" * 30 + " " + "a" * 30, "a" * 30 + "\x00" + "a" * 30):
        with pytest.raises(ValueError):
            secret_key.validate(value)


def test_replace_keeps_backup(tmp_path):
    path = tmp_path / "secret_key"
    path.write_text(VALID)
    new = "b" * 60
    secret_key.replace(path, new + "\n")
    assert path.read_text() == new
    assert mode(path) == 0o600
    backup = tmp_path / "secret_key.bak"
    assert backup.read_text() == VALID
    assert mode(backup) == 0o600
    assert sorted(p.name for p in tmp_path.iterdir()) == ["secret_key", "secret_key.bak"]


def test_replace_invalid_leaves_file(tmp_path):
    path = tmp_path / "secret_key"
    path.write_text(VALID)
    with pytest.raises(ValueError):
        secret_key.replace(path, "kurz")
    assert path.read_text() == VALID
    assert not (tmp_path / "secret_key.bak").exists()


def test_env_wins(tmp_path):
    path = tmp_path / "secret_key"
    assert secret_key.resolve("aus-der-variable", debug=False, path=path) == ("aus-der-variable", "env")
    assert secret_key.resolve("aus-der-variable", debug=True, path=path) == ("aus-der-variable", "env")
    assert not path.exists()
    assert secret_key.resolve(None, debug=True, path=path) == (secret_key.DEBUG_KEY, "debug")
    assert not path.exists()
    key, source = secret_key.resolve(None, debug=False, path=path)
    assert source == "file" and path.read_text() == key
    # Einstellungen der Tests: PORTAL_SECRET_KEY ist gesetzt
    assert settings.SECRET_KEY_SOURCE == "env"


def test_fallback_write_error_removes_file(tmp_path, monkeypatch):
    """Scheitert das Schreiben auf dem Ersatzweg, bleibt keine leere Schlüsseldatei zurück."""
    path = tmp_path / "secret_key"

    def no_fsync(fd):
        raise OSError("Datenträger voll")

    monkeypatch.setattr(secret_key.os, "fsync", no_fsync)
    with pytest.raises(secret_key.SecretKeyError, match="nicht schreiben"):
        secret_key._create_exclusive(path, VALID)
    assert not path.exists()
