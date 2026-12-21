from django.core.management.base import BaseCommand

from portal.accounts import setup


class Command(BaseCommand):
    help = (
        "Erzeugt einen neuen Einrichtungscode, solange es keinen Benutzer gibt, und schreibt ihn ins Log und auf die "
        "Standardausgabe. Ein älterer Code wird ungültig."
    )

    def handle(self, *args: object, **options: object) -> None:
        if not setup.needs_setup():
            self.stderr.write("Das Portal ist bereits eingerichtet.")
            return
        self.stdout.write(setup.issue_code())
