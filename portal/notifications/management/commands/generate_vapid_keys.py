"""VAPID-Schlüssel für die Variablen PORTAL_VAPID_PUBLIC_KEY und PORTAL_VAPID_PRIVATE_KEY.

Nur nötig, wenn die Schlüssel bewusst außerhalb der Datenbank liegen sollen: Ohne die Variablen erzeugt das Portal
beim ersten Bedarf selbst ein Paar und speichert es in der Datenbank.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from portal.notifications.services import generate_vapid_pair


class Command(BaseCommand):
    help = (
        "Erzeugt ein VAPID-Schlüsselpaar für die Variablen. Ohne Variablen erzeugt das Portal die Schlüssel selbst "
        "und speichert sie in der Datenbank."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        public, private = generate_vapid_pair()
        self.stdout.write(f"PORTAL_VAPID_PUBLIC_KEY={public}")
        self.stdout.write(f"PORTAL_VAPID_PRIVATE_KEY={private}")
        self.stdout.write(
            "Den privaten Schlüssel geheim halten (Secret-Verwaltung der Container-Plattform). "
            "Ein neues Paar beendet alle Abos für Push-Benachrichtigungen."
        )
