"""Hooks der Mitgliedschaft für andere Teile der App (z. B. SEPA-Mandate: Ein Mandat endet mit dem Austritt aus dem
Verein und lebt beim Zurücknehmen wieder auf). Gesendet in der Transaktion der Änderung, ``sender`` ist
``Resignation``, Argumente ``resignation`` (Verein: ``resignation.department is None``) und ``by`` (wer geändert
hat). Empfänger schreiben nur in die Datenbank; Mails nur über ``transaction.on_commit``."""

from __future__ import annotations

from django.dispatch import Signal

# Austritt erklärt (auch von der Vereinsleitung eingetragen)
resignation_declared = Signal()
# Austrittsdatum geändert (``resignation.left_on`` ist das neue Datum)
resignation_date_changed = Signal()
# Austritt zurückgenommen
resignation_withdrawn = Signal()
