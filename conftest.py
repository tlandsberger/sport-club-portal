"""Gemeinsame Test-Einstellungen: kein Manifest für statische Dateien, Mails im Speicher, schnelles Hashing."""

import pytest


@pytest.fixture(autouse=True)
def _test_settings(settings, tmp_path):
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    settings.MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.IMPORT_DIR = tmp_path / "imports"
    settings.SECURE_SSL_REDIRECT = False
    # Ohne Benutzer würde jede Seite zu „Portal einrichten“ führen; die Einrichtungstests schalten das wieder ein.
    settings.INITIAL_SETUP_REDIRECT = False
    # Ratenbegrenzung von allauth zählt im Cache je Benutzer-ID; IDs wiederholen sich zwischen Tests.
    from django.core.cache import cache

    cache.clear()
    # VAPID-Schlüssel merkt sich der Prozess; die Datenbank jedes Tests beginnt leer.
    from portal.notifications.services import reset_vapid_cache

    reset_vapid_cache()


@pytest.fixture
def person(db):
    from portal.people.models import Person

    return Person.objects.create(first_name="Mia", last_name="Muster")


@pytest.fixture
def turnen(db):
    from portal.club.models import Department

    return Department.objects.create(name="Turnen", position=1)


@pytest.fixture
def athletics(db):
    from portal.club.models import Department

    return Department.objects.create(name="Leichtathletik", position=2)


@pytest.fixture
def person_with_user(person):
    from portal.accounts.tests.factories import make_user

    make_user("mia@example.org", person=person)
    person.refresh_from_db()
    return person


# Rechte-Matrix (``portal/people/rights.py``): Verein, Turnen und Leichtathletik mit je einer Person pro Rolle.


def _club_member(first_name: str, *departments):
    from datetime import date

    from portal.people.models import ClubMembership, DepartmentMembership, Person

    person = Person.objects.create(first_name=first_name, last_name="Muster")
    ClubMembership.objects.create(person=person, joined_on=date(2020, 1, 1))
    for department in departments:
        DepartmentMembership.objects.create(person=person, department=department, joined_on=date(2020, 1, 1))
    return person


@pytest.fixture
def child(turnen):
    """Abteilungsmitglied Turnen ohne eigenen Benutzer, vertreten von ``parent``; minderjährig."""
    from datetime import date

    person = _club_member("Kim", turnen)
    person.last_name = "Beispiel"
    person.birth_date = date(2015, 5, 1)
    person.save()
    return person


@pytest.fixture
def athletics_member(athletics):
    """Abteilungsmitglied Leichtathletik."""
    return _club_member("Lea", athletics)


@pytest.fixture
def users(turnen, athletics, child, athletics_member):
    """Benutzer der Matrix: ``club_head``, ``club_admin``, ``turnen_head``, ``turnen_admin``, ``trainer`` (Turnen),
    ``parent`` (vertritt ``child``) und ``athletics_member``."""
    from portal.accounts.tests.factories import make_user
    from portal.people.models import Representation, RoleKind
    from portal.people.services import assign_role

    def user_for(key, person=None):
        return make_user(f"{key.replace('_', '-')}@example.org", first_name=key.title(), person=person)

    result = {
        "club_head": make_user("club-head@example.org", RoleKind.CLUB_HEAD, first_name="Clara"),
        "club_admin": make_user("club-admin@example.org", RoleKind.CLUB_ADMIN, first_name="Ada"),
        "turnen_head": user_for("turnen_head", _club_member("Tom", turnen)),
        "turnen_admin": user_for("turnen_admin", _club_member("Tina", turnen)),
        "trainer": user_for("trainer", _club_member("Theo", turnen)),
        "parent": user_for("parent"),
        "athletics_member": user_for("athletics_member", athletics_member),
    }
    assign_role(result["turnen_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assign_role(result["turnen_admin"].person, RoleKind.DEPARTMENT_ADMIN, turnen, by=None)
    assign_role(result["trainer"].person, RoleKind.TRAINER, turnen, by=None)
    Representation.objects.create(representative=result["parent"].person, represented=child)
    for user in result.values():
        user.refresh_from_db()
    return result


@pytest.fixture
def client_for(users):
    """``client_for("turnen_head")`` liefert einen angemeldeten Client dieses Benutzers."""
    from django.test import Client

    def make(name):
        client = Client()
        client.force_login(users[name])
        return client

    return make


# Eigene Felder (``portal/people/fields.py``)


@pytest.fixture
def member_in_turnen(turnen):
    from datetime import date

    from portal.people.models import Person
    from portal.people.services import join_club, join_department

    person = Person.objects.create(first_name="Nora", last_name="Muster")
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    return person


@pytest.fixture
def turnen_profile(member_in_turnen, turnen):
    from portal.people.models import DepartmentProfile

    return DepartmentProfile.objects.get(person=member_in_turnen, department=turnen)


@pytest.fixture
def weight_field(turnen):
    from portal.people.models import FieldDefinition, FieldType

    return FieldDefinition.objects.create(
        department=turnen, key="gewicht", label="Gewicht", type=FieldType.NUMBER, unit="kg", position=1
    )


@pytest.fixture
def level_field(turnen):
    from portal.people.models import FieldDefinition, FieldOption, FieldType

    field = FieldDefinition.objects.create(
        department=turnen, key="stufe", label="Stufe", type=FieldType.CHOICE, position=2
    )
    for position, label in enumerate(["Anfänger", "Fortgeschritten", "Wettkampf"], start=1):
        FieldOption.objects.create(field=field, label=label, position=position)
    return field


@pytest.fixture
def other_option(athletics):
    from portal.people.models import FieldDefinition, FieldOption, FieldType

    field = FieldDefinition.objects.create(department=athletics, key="stufe", label="Stufe", type=FieldType.CHOICE)
    return FieldOption.objects.create(field=field, label="Fremd", position=1)


# Personenverwaltung (``portal/people/views.py``)


@pytest.fixture
def single_department(athletics):
    """Einspartenverein: nur Turnen bleibt aktiv (mit ``turnen``)."""
    athletics.is_active = False
    athletics.save()


@pytest.fixture
def person_in_club(db):
    """Vereinsmitglied ohne Abteilung."""
    return _club_member("Paul")


# Branding (``portal/club/branding.py``)


@pytest.fixture
def png_bytes():
    """Kleines PNG (64 × 48 Pixel) mit Transparenz, erzeugt mit Pillow."""
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGBA", (64, 48), (29, 78, 216, 255)).save(buffer, format="PNG")
    return buffer.getvalue()
