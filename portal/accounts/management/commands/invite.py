from argparse import ArgumentParser

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from portal.accounts.services import InvitationError, invitation_url, invite
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role, create_person


class Command(BaseCommand):
    help = (
        "Lädt eine Person ein und gibt den Link aus – Rettungsweg ohne Oberfläche, z. B. "
        "docker exec portal python manage.py invite du@example.org --admin. Gibt es keine Person mit dieser "
        "E-Mail-Adresse, wird sie angelegt."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("email")
        parser.add_argument("--first-name", default="", help="Vorname einer neu angelegten Person")
        parser.add_argument("--last-name", default="", help="Nachname einer neu angelegten Person")
        parser.add_argument("--admin", action="store_true", help="mit der Rolle Vereinsadministrator")
        parser.add_argument("--no-mail", action="store_true", help="keine Mail verschicken, nur den Link ausgeben")

    @transaction.atomic
    def handle(self, *args: object, **options: object) -> None:
        email = str(options["email"]).strip().lower()
        person = Person.objects.filter(user__email=email).first() or Person.objects.filter(email__iexact=email).first()
        if person is None:
            first_name = str(options["first_name"]) or ("Vereinsadministrator" if options["admin"] else "")
            data = {
                "first_name": first_name or email.split("@")[0],
                "last_name": str(options["last_name"]),
                "email": email,
            }
            person = create_person(data, None, how="Befehl invite")
        if options["admin"] and not person.role_assignments.filter(kind=RoleKind.CLUB_ADMIN).exists():
            assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
        try:
            invitation = invite(person, email, None, send=not options["no_mail"])
        except InvitationError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"Einladung für {invitation.email}: {invitation_url(invitation)}")
