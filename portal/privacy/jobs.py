"""Ein gemeinsamer Tagesjob für den Datenschutz in fester Reihenfolge: Volljährigkeit, dann Vormerken,
dann Löschen. So werden Vertreter am Tag der Volljährigkeit vorgemerkt. Die Vorankündigung
(``majority.announce``) läuft als eigener Job tagsüber. Ein Fehler in einem Schritt hält die folgenden nicht auf."""

from __future__ import annotations

import logging

from django.utils import timezone

from . import deletion, lifecycle, majority

logger = logging.getLogger(__name__)


def daily() -> None:
    today = timezone.localdate()
    try:
        majority.end_representations(today)
    except Exception:
        logger.exception("Datenschutz: Lösen der Vertretungen Volljähriger fehlgeschlagen")
    try:
        lifecycle.refresh(today)
    except Exception:
        logger.exception("Datenschutz: Vormerken zur Löschung fehlgeschlagen")
    try:
        deletion.run(today)
    except Exception:
        logger.exception("Datenschutz: Löschen fälliger Vormerkungen fehlgeschlagen")
