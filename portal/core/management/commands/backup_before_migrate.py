from django.core.management.base import BaseCommand

from portal.core.backup import pre_migration_backup


class Command(BaseCommand):
    help = "Schreibt vor dem Migrieren ein Backup, falls Migrationen offen sind (beim Start des Containers)."

    def handle(self, *args: object, **options: object) -> None:
        path = pre_migration_backup()
        self.stdout.write(f"Backup vor Migration: {path}" if path else "Keine offenen Migrationen, kein Backup nötig.")
