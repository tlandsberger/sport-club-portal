"""Demo-Daten für Entwicklung, Vorführung und E2E-Tests: der fiktive „TSV Musterstadt“.

Legt den Verein, die Abteilungen Leichtathletik und Turnen mit je zwei eigenen Feldern und dreizehn Personen mit
allen Rollen und zwei Vertretungen an, dazu die Demo-Daten angemeldeter Module (``portal/people/demo.py``, z. B.
Veranstaltungen, Tarife und Mitgliedsanträge und zwei ausgetretene, zur Löschung vorgemerkte Personen). Personen mit
Benutzer melden sich mit ``DEMO_PASSWORD`` an (siehe ``e2e/helpers.ts``).

Läuft nur mit ``PORTAL_DEBUG=true`` oder ausdrücklich mit ``--force`` (E2E-Container) und nur in ein leeres Portal
(höchstens der Vereinsadministrator aus „Portal einrichten“ darf schon da sein). Ein zweiter Lauf ändert nichts.
"""

from __future__ import annotations

from argparse import ArgumentParser
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from allauth.account.models import EmailAddress
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from portal.accounts.models import User
from portal.club.models import Club, Department
from portal.core import audit
from portal.core.models import Area
from portal.people import demo as demo_data
from portal.people import fields, services
from portal.people.models import DepartmentProfile, FieldType, Person, RoleKind

DEMO_PASSWORD = "Demo-Passwort-123"  # noqa: S105 – bewusst bekannt, nur für Demo und E2E-Tests
DOMAIN = "musterstadt.example"
CLUB_JOINED = date(2019, 1, 1)
DEPARTMENT_JOINED = date(2020, 1, 1)

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

ATHLETICS = "Leichtathletik"
TURNEN = "Turnen"

# Abteilung → eigene Felder (Bezeichnung, Art, Auswahlwerte, selbst änderbar)
FIELDS: dict[str, list[tuple[str, str, list[str], bool]]] = {
    ATHLETICS: [
        ("Disziplin", FieldType.CHOICE, ["Sprint", "Mittelstrecke", "Sprung", "Wurf"], True),
        ("Startpassnummer", FieldType.TEXT, [], False),
    ],
    TURNEN: [
        ("Riege", FieldType.CHOICE, ["Kinderriege", "Jugendriege", "Erwachsenenriege"], False),
        ("Hallenschlüssel", FieldType.BOOLEAN, [], False),
    ],
}


@dataclass
class DemoPerson:
    first_name: str
    last_name: str
    birth_date: date
    gender: str
    member: bool = True
    departments: tuple[str, ...] = ()
    roles: tuple[tuple[RoleKind, str | None], ...] = ()
    user: bool = True
    values: dict[str, dict[str, Any]] = field(default_factory=dict)
    phone: str = ""

    @property
    def email(self) -> str:
        local = f"{self.first_name}.{self.last_name}".lower().translate(_UMLAUTS)
        return f"{local}@{DOMAIN}"


PERSONS = (
    DemoPerson("Vera", "Vogt", date(1968, 3, 14), "w", roles=((RoleKind.CLUB_HEAD, None),)),
    DemoPerson("Achim", "Albers", date(1975, 9, 2), "m", roles=((RoleKind.CLUB_ADMIN, None),)),
    DemoPerson(
        "Lena",
        "Lorenz",
        date(1982, 6, 21),
        "w",
        departments=(ATHLETICS,),
        roles=((RoleKind.DEPARTMENT_HEAD, ATHLETICS),),
    ),
    DemoPerson(
        "Anja",
        "Arndt",
        date(1990, 1, 8),
        "w",
        departments=(ATHLETICS,),
        roles=((RoleKind.DEPARTMENT_ADMIN, ATHLETICS),),
    ),
    DemoPerson(
        "Ulf",
        "Ufer",
        date(1995, 11, 30),
        "m",
        departments=(ATHLETICS,),
        roles=((RoleKind.TRAINER, ATHLETICS),),
        values={ATHLETICS: {"disziplin": "Mittelstrecke", "startpassnummer": "LA-0815"}},
    ),
    DemoPerson(
        "Ben",
        "Becker",
        date(2001, 4, 17),
        "m",
        departments=(ATHLETICS,),
        values={ATHLETICS: {"disziplin": "Sprint"}},
    ),
    DemoPerson(
        "Tom", "Tiedemann", date(1979, 2, 5), "m", departments=(TURNEN,), roles=((RoleKind.DEPARTMENT_HEAD, TURNEN),)
    ),
    DemoPerson(
        "Tina", "Thiel", date(1987, 8, 19), "w", departments=(TURNEN,), roles=((RoleKind.DEPARTMENT_ADMIN, TURNEN),)
    ),
    DemoPerson(
        "Paula",
        "Peters",
        date(1998, 12, 3),
        "w",
        departments=(TURNEN,),
        roles=((RoleKind.TRAINER, TURNEN),),
        values={TURNEN: {"riege": "Jugendriege", "hallenschluessel": True}},
    ),
    # Elternteil ohne eigene Mitgliedschaft, vertritt Mia und Emil
    DemoPerson("Petra", "Meyer", date(1984, 7, 9), "w", member=False),
    DemoPerson(
        "Mia",
        "Meyer",
        date(2016, 5, 12),
        "w",
        departments=(TURNEN,),
        user=False,
        values={TURNEN: {"riege": "Kinderriege"}},
        phone="0170 1234567",
    ),
    DemoPerson("Karl", "Krüger", date(1958, 10, 27), "m", user=False),
    # Zweites Kind von Petra (andere Abteilung als Mia): „Termine“ zeigt die Leiste „Alle · Emil · Mia“
    DemoPerson(
        "Emil",
        "Meyer",
        date(2013, 3, 4),
        "m",
        departments=(ATHLETICS,),
        user=False,
        values={ATHLETICS: {"disziplin": "Sprint"}},
    ),
)
# Vertreter → vertretene Person (Vorname)
REPRESENTATIONS = (("Petra", "Mia"), ("Petra", "Emil"))


class Command(BaseCommand):
    help = (
        "Legt Demo-Daten an (TSV Musterstadt, Leichtathletik und Turnen, dreizehn Personen mit allen Rollen, "
        "Veranstaltungen, Termine, Erklärungen, Nachweise, Einwilligungen, Shop und Mitgliedschaft). "
        "Nur mit PORTAL_DEBUG=true oder --force und nur in ein leeres Portal; ein zweiter Lauf ändert nichts."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--force", action="store_true", help="auch ohne PORTAL_DEBUG ausführen (z. B. im Container der E2E-Tests)"
        )

    def handle(self, *args: object, **options: object) -> None:
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "Demo-Daten gehören nicht in ein echtes Portal. "
                "Nur mit PORTAL_DEBUG=true oder ausdrücklich mit --force."
            )
        if self._seeded():
            self.stdout.write("Die Demo-Daten sind schon angelegt, nichts zu tun.")
            return
        if self._has_data():
            raise CommandError(
                "Das Portal enthält schon Daten (Abteilungen oder Personen). Demo-Daten nur in ein leeres Portal."
            )
        with transaction.atomic():
            self._seed()
        self.stdout.write(
            self.style.SUCCESS(
                f"Demo-Daten angelegt: {len(PERSONS)} Personen, Anmeldung mit vorname.nachname@{DOMAIN} "
                f"und dem Passwort {DEMO_PASSWORD}."
            )
        )

    @staticmethod
    def _seeded() -> bool:
        return (
            Person.objects.filter(email=PERSONS[0].email).exists() and Department.objects.filter(name=TURNEN).exists()
        )

    @staticmethod
    def _has_data() -> bool:
        """Mehr als der erste Vereinsadministrator (aus „Portal einrichten“, ``portal.accounts.setup``) ist schon da."""
        if Department.objects.exists():
            return True
        return Person.objects.exclude(role_assignments__kind=RoleKind.CLUB_ADMIN).exists()

    def _seed(self) -> None:
        club = Club.load()
        club.name = "TSV Musterstadt"
        club.short_name = "TSV"
        club.place = "Musterstadt"
        club.contact_email = f"info@{DOMAIN}"
        club.website_url = f"https://www.{DOMAIN}"
        club.welcome_text = "Schön, dass du da bist! Hier findest du alles rund um deinen Verein."
        club.mail_sender_name = "TSV Musterstadt"
        club.save()
        audit.log(Area.CLUB, "seed_demo", "Demo-Daten angelegt (TSV Musterstadt)", actor=None)

        departments = {
            name: Department.objects.create(name=name, position=position)
            for position, name in enumerate((ATHLETICS, TURNEN), start=1)
        }
        for name, definitions in FIELDS.items():
            for label, kind, options, self_editable in definitions:
                definition = fields.create_field(
                    departments[name], {"label": label, "type": kind, "self_editable": self_editable}, by=None
                )
                for option in options:
                    fields.add_option(definition, option, by=None)

        persons: dict[str, Person] = {}
        for demo in PERSONS:
            persons[demo.first_name] = self._person(demo, departments)
        for representative, represented in REPRESENTATIONS:
            services.link_representative(persons[representative], persons[represented], by=None)
        demo_data.run(departments, persons)  # z. B. Veranstaltungen (portal/events/demo.py)

    def _person(self, demo: DemoPerson, departments: dict[str, Department]) -> Person:
        how = "Demo-Daten"
        person = services.create_person(
            {
                "first_name": demo.first_name,
                "last_name": demo.last_name,
                "birth_date": demo.birth_date,
                "gender": demo.gender,
                "email": demo.email,
                "city": "Musterstadt",
                "phone": demo.phone,
            },
            by=None,
            how=how,
        )
        if demo.user:
            user = User.objects.create_user(demo.email, DEMO_PASSWORD, person=person)
            EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        if demo.member:
            services.join_club(person, CLUB_JOINED, by=None, how=how)
        for name in demo.departments:
            services.join_department(person, departments[name], DEPARTMENT_JOINED, by=None, how=how)
        for kind, department in demo.roles:
            services.assign_role(person, kind, departments[department] if department else None, by=None)
        for name, values in demo.values.items():
            profile = DepartmentProfile.objects.get(person=person, department=departments[name])
            definitions = {f.key: f for f in departments[name].fields.prefetch_related("options")}
            raw = {
                key: _option_id(definitions[key], value) if definitions[key].type == FieldType.CHOICE else value
                for key, value in values.items()
            }
            fields.set_values(profile, raw, by=None, how=how)
        return person


def _option_id(definition: Any, label: str) -> int:
    return int(next(option.pk for option in definition.options.all() if option.label == label))
