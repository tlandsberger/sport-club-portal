from django.core.management.base import BaseCommand

from portal.accounts.services import ensure_initial_admin, invitation_url


class Command(BaseCommand):
    help = "Lädt PORTAL_INITIAL_ADMIN_EMAIL als Vereinsadministrator ein, solange es keinen eingerichteten gibt."

    def handle(self, *args: object, **options: object) -> None:
        invitation = ensure_initial_admin()
        if invitation:
            self.stdout.write(f"Einladung an {invitation.email} verschickt: {invitation_url(invitation)}")
