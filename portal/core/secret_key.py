"""Geheimschlüssel des Portals (``SECRET_KEY``) als Datei im Datenverzeichnis.

``PORTAL_SECRET_KEY`` hat Vorrang. Ohne Variable liest das Portal ``PORTAL_DATA_DIR/secret_key``; fehlt die Datei,
erzeugt es beim ersten Start einen zufälligen Schlüssel und legt ihn atomar mit Rechten 600 an. Starten mehrere
Prozesse gleichzeitig, gewinnt genau einer, die anderen lesen seinen Schlüssel.

Wird von ``settings.py`` vor dem Laden der Apps genutzt und importiert deshalb nichts aus Django. Kein Schlüssel
erscheint je in einer Meldung.
"""

from __future__ import annotations

import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path

MIN_LENGTH = 50
MAX_LENGTH = 200
DEBUG_KEY = "dev-only-secret-key"
BACKUP_SUFFIX = ".bak"
# So lange warten wir auf einen anderen Prozess, der die Datei gerade angelegt, aber noch nicht geschrieben hat.
WAIT_SECONDS = 5.0


class SecretKeyError(RuntimeError):
    """Der Schlüssel lässt sich nicht lesen oder anlegen; die Meldung enthält nie den Schlüssel."""


def validate(value: str) -> str:
    """Den Schlüssel getrimmt zurückgeben; ``ValueError`` mit deutschem Text, wenn er nicht taugt."""
    value = value.strip()
    if not MIN_LENGTH <= len(value) <= MAX_LENGTH:
        raise ValueError(f"Der Schlüssel muss {MIN_LENGTH} bis {MAX_LENGTH} Zeichen lang sein.")
    if not value.isprintable() or any(char.isspace() for char in value):
        raise ValueError("Der Schlüssel darf nur druckbare Zeichen ohne Leerzeichen oder Zeilenumbrüche enthalten.")
    return value


def generate() -> str:
    return secrets.token_urlsafe(64)


def _read(path: Path) -> str:
    try:
        return validate(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise SecretKeyError(f"Die Schlüsseldatei {path} lässt sich nicht lesen ({type(error).__name__}).") from None
    except ValueError as error:
        raise SecretKeyError(
            f"Die Schlüsseldatei {path} ist ungültig: {error} Stelle sie aus einem Export wieder her oder lösche sie "
            "bewusst (alle werden abgemeldet, gespeicherte Passwörter wie das für den Mail-Versand müssen neu "
            "eingegeben werden)."
        ) from None


def _wait_and_read(path: Path) -> str:
    """Die Datei eines anderen Prozesses lesen, sobald sie geschrieben ist."""
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            if path.stat().st_size > 0:
                break
        except FileNotFoundError:
            pass
        time.sleep(0.02)
    return _read(path)


def _cannot_create(path: Path, error: OSError) -> SecretKeyError:
    return SecretKeyError(
        f"Die Schlüsseldatei {path} lässt sich nicht anlegen ({type(error).__name__}). Sorge dafür, dass das "
        "Datenverzeichnis (PORTAL_DATA_DIR) beschreibbar ist, oder setze PORTAL_SECRET_KEY."
    )


def _write_temp(path: Path, key: str) -> Path:
    """Den Schlüssel in eine temporäre Datei mit Rechten 600 neben ``path`` schreiben."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(key)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _create_exclusive(path: Path, key: str) -> bool:
    """Ersatzweg ohne harte Links: Datei mit ``O_EXCL`` anlegen und schreiben. Falsch, wenn es sie schon gibt."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    except OSError as error:
        raise _cannot_create(path, error) from None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(key)
            file.flush()
            os.fsync(file.fileno())
    except BaseException as error:
        # Keine halb geschriebene Datei zurücklassen: Sie würde jeden weiteren Start blockieren.
        path.unlink(missing_ok=True)
        if isinstance(error, OSError):
            raise SecretKeyError(
                f"Die Schlüsseldatei {path} lässt sich nicht schreiben ({type(error).__name__})."
            ) from None
        raise
    return True


def load_or_create(path: Path) -> str:
    """Den Schlüssel aus ``path`` lesen; fehlt die Datei, einen neuen erzeugen und mit Rechten 600 anlegen.

    Der Schlüssel entsteht vollständig in einer temporären Datei und wird per hartem Link als ``path`` sichtbar:
    atomar, scheitert, wenn ein anderer Prozess schneller war, und ``path`` existiert nie leer – auch nicht nach
    einem Abbruch. Nur wo das Dateisystem keine harten Links kann, gilt der Weg über ``O_EXCL``.
    """
    if path.exists():
        return _wait_and_read(path)
    key = generate()
    try:
        tmp = _write_temp(path, key)
    except OSError as error:
        raise _cannot_create(path, error) from None
    try:
        os.link(tmp, path)
    except FileExistsError:
        return _wait_and_read(path)
    except OSError:
        if not _create_exclusive(path, key):
            return _wait_and_read(path)
    finally:
        tmp.unlink(missing_ok=True)
    return key


def replace(path: Path, value: str) -> None:
    """Den Schlüssel atomar ersetzen (``ValueError``, wenn er nicht taugt); die bisherige Datei bleibt als
    ``secret_key.bak``."""
    key = validate(value)
    tmp = _write_temp(path, key)
    try:
        if path.exists():
            backup = path.with_name(path.name + BACKUP_SUFFIX)
            backup.unlink(missing_ok=True)
            backup_fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(backup_fd, "wb") as target, path.open("rb") as source:
                shutil.copyfileobj(source, target)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def resolve(env_value: str | None, *, debug: bool, path: Path) -> tuple[str, str]:
    """Schlüssel und Herkunft für ``settings.py``: ``"env"`` (Variable), ``"debug"`` (Entwicklung) oder ``"file"``."""
    if env_value:
        return env_value, "env"
    if debug:
        return DEBUG_KEY, "debug"
    return load_or_create(path), "file"
