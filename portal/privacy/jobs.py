"""Ein gemeinsamer Tagesjob für den Datenschutz in fester Reihenfolge (Ruling P1): Volljährigkeit, dann Vormerken,
dann Löschen. So werden Vertreter am Tag der Volljährigkeit vorgemerkt. Die Vorankündigung
(``majority.announce``) läuft als eigener Job tagsüber."""

from __future__ import annotations

from django.utils import timezone

from . import deletion, lifecycle, majority


def daily() -> None:
    today = timezone.localdate()
    majority.end_representations(today)
    lifecycle.refresh(today)
    deletion.run(today)
