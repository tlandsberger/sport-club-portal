"""Das Portal neu starten, damit z. B. ein importierter Geheimschlüssel gilt.

Gunicorn läuft mit einem Worker ohne ``preload_app`` (``gunicorn.conf.py``). Ein ``SIGHUP`` an den Hauptprozess
startet den Worker sauber neu; der neue lädt die Einstellungen und damit ``secret_key`` neu. Die PID des
Hauptprozesses setzt ``gunicorn.conf.py`` im Worker als ``PORTAL_GUNICORN_MASTER_PID`` (interne Variable, nicht im
Betrieb setzen). Signalisiert wird nur, wenn sie dem eigenen Elternprozess entspricht – nie einem fremden Prozess
(``runserver``, pytest, ``manage.py``).
"""

from __future__ import annotations

import logging
import os
import signal
import threading

from django.db import transaction

log = logging.getLogger(__name__)

MASTER_PID_ENV = "PORTAL_GUNICORN_MASTER_PID"
# Kurz warten, damit die Antwort mit der Weiterleitung noch rausgeht, bevor der Worker endet.
DELAY_SECONDS = 1.0


def master_pid() -> int | None:
    """PID des Gunicorn-Hauptprozesses, wenn das Portal darunter läuft, sonst ``None``."""
    value = os.environ.get(MASTER_PID_ENV, "")
    if not value.isdigit():
        return None
    pid = int(value)
    # PID 1 ist erlaubt: Im Image startet docker-entrypoint.sh Gunicorn mit exec.
    if pid <= 0 or pid != os.getppid():
        return None
    return pid


def _send(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGHUP)
    except OSError as error:
        log.warning("Neustart des Portals fehlgeschlagen (%s)", type(error).__name__)
    else:
        log.info("Neustart des Portals angefordert")


def request_restart() -> bool:
    """Neustart nach dem Commit anfordern. Falsch, wenn das Portal nicht unter Gunicorn läuft (dann von Hand)."""
    pid = master_pid()
    if pid is None:
        return False

    def schedule() -> None:
        timer = threading.Timer(DELAY_SECONDS, _send, args=(pid,))
        timer.daemon = True
        timer.start()

    transaction.on_commit(schedule)
    return True
