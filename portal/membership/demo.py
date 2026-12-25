"""Demo-Daten der Mitgliedschaft (``manage.py seed_demo``), angemeldet in ``apps.py``.

- Tarife beim Verein („Erwachsene“, „Kinder und Jugendliche“), in der Leichtathletik und im Turnen; jede laufende
  Mitgliedschaft der Demo-Personen hat einen passenden Tarif („Tarif prüfen“ bleibt leer).
- Kündigungsregeln: Verein 3 Monate zum Jahresende, Turnen 1 Monat zum Quartalsende.
- Gläubiger-ID (Testwert), Datenschutzerklärung des Vereins, „Mitgliedsanträge annehmen“ an.
- SEPA-Mandate von Papier mit Test-IBANs (nicht für Mia: ihre Personenseite ist ein Referenzbild).
- Zwei offene Mitgliedsanträge: Hanna Hartmann (volljährig, Verein und Leichtathletik) und Lotta Meyer (Kind, von
  Petra unter „Ich“ gestellt, Verein und Turnen).
- Karl Krüger ist ausgetreten (schriftlich, von Vera eingetragen und damit zur Kenntnis genommen).
- 51 abgelehnte öffentliche Anträge erfundener Namen (ohne Personen), damit „Entschieden“ eine zweite Seite hat.

Alles ohne Benachrichtigungen und Mails: Austritt und der Antrag der volljährigen Person entstehen deshalb ohne die
Services, die eine Mail schicken. „Zu tun“ bekommt nur für die Vereinsleitung die zwei Anträge dazu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import islice, product
from typing import Any

from django.utils import timezone

from portal.accounts.models import User
from portal.club.models import Club, Department
from portal.core import audit
from portal.core.models import Area
from portal.people import services as people
from portal.people.models import ClubMembership, DepartmentMembership, Person

from . import config, mandates, resignation, services, tariffs
from .changes import own_changes
from .models import (
    DEFAULT_MANDATE_TEXT,
    AgeMode,
    Decision,
    Interval,
    MembershipRequest,
    NoticePeriod,
    NoticeRule,
    RequestItem,
    RequestStatus,
    Resignation,
    Tariff,
)

# Nach Abrechnungen, Erklärungen, Datenschutz und Shop: Die Einwilligung der Anträge steht dann schon.
PHASE = 7

CREDITOR_ID = "DE98ZZZ09999999999"
PRIVACY_URL = "https://www.musterstadt.example/datenschutz"
CLUB_HINT = "Die Kündigung ist mit drei Monaten Frist zum Jahresende möglich."
TURNEN_HINT = "Aus der Abteilung Turnen kannst du mit einem Monat Frist zum Quartalsende austreten."
# Testwerte mit gültigen Prüfziffern: Vorname des Mitglieds → (Kontoinhaber, IBAN)
MANDATES = {
    "Lena": ("Lena Lorenz", "DE02120300000000202051"),
    "Ben": ("Ben Becker", "DE89370400440532013000"),
    "Tom": ("Tom Tiedemann", "DE02500105170137075030"),
    "Emil": ("Petra Meyer", "DE02100500000054540402"),
    "Karl": ("Karl Krüger", "DE88100900001234567892"),
}
MANDATE_GRANTED = date(2019, 1, 1)
RESIGNED = "Karl"
# Abgelehnte Anträge für die zweite Seite in „Entschieden“ (50 je Seite)
REJECTED_REQUESTS = 51
REJECTED_FIRST_NAMES = ("Alva", "Bruno", "Carla", "Dario", "Edda", "Fiete", "Greta", "Hugo")
REJECTED_LAST_NAMES = ("Abendroth", "Birkner", "Dornfeld", "Eschbach", "Felsing", "Grunewald", "Hollerbach")


def create(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    if Tariff.objects.exists():
        return
    athletics, turnen = departments["Leichtathletik"], departments["Turnen"]
    head = persons["Vera"].user
    catalog = _tariffs(athletics, turnen, head)
    _rules(turnen, head)

    club = Club.load()
    club.privacy_url = PRIVACY_URL
    club.save(update_fields=["privacy_url"])
    config.save_sepa(creditor_id=CREDITOR_ID, mandate_text=DEFAULT_MANDATE_TEXT, by=head)
    config.save_settings(accepting=True, age_mode=AgeMode.YEAR, by=head)

    _assign(persons, catalog, head)
    for first_name, (holder, iban) in MANDATES.items():
        mandates.record_paper(persons[first_name], holder, iban, "", MANDATE_GRANTED, by=head)
    _resign(persons[RESIGNED], head)
    _adult_request(athletics, catalog)
    _child_request(turnen, catalog, persons["Petra"].user)
    _rejected_requests(catalog["adult"])


def _tariffs(athletics: Department, turnen: Department, by: User) -> dict[str, Tariff]:
    rows: list[tuple[str, Department | None, str, str, str, int | None, int | None]] = [
        ("adult", None, "Erwachsene", "96.00", Interval.YEARLY, 18, None),
        ("youth", None, "Kinder und Jugendliche", "48.00", Interval.YEARLY, None, 17),
        ("athletics_adult", athletics, "Leichtathletik Erwachsene", "15.00", Interval.QUARTERLY, 18, None),
        ("athletics_youth", athletics, "Leichtathletik Jugend", "9.00", Interval.QUARTERLY, None, 17),
        ("turnen", turnen, "Turnen", "4.50", Interval.MONTHLY, None, None),
    ]
    created = {}
    for position, (key, department, name, amount, interval, min_age, max_age) in enumerate(rows, start=1):
        tariff = Tariff(
            department=department,
            name=name,
            amount=Decimal(amount),
            interval=interval,
            min_age=min_age,
            max_age=max_age,
            position=position,
        )
        created[key] = tariffs.save_tariff(tariff, by=by)
    return created


def _rules(turnen: Department, by: User) -> None:
    for department, months, period, text in (
        (None, 3, NoticePeriod.YEAR, CLUB_HINT),
        (turnen, 1, NoticePeriod.QUARTER, TURNEN_HINT),
    ):
        tariffs.save_notice_rule(NoticeRule(department=department, months=months, period=period, text=text), by=by)


def _assign(persons: dict[str, Person], catalog: dict[str, Tariff], by: User) -> None:
    """Je laufender Mitgliedschaft der Demo-Personen den passenden Tarif, seit dem Eintritt."""
    today = timezone.localdate()
    ids = [person.pk for person in persons.values()]
    for club in ClubMembership.objects.filter(person_id__in=ids).select_related("person"):
        adult = catalog["adult"].fits_age(tariffs.age_for_tariffs(club.person, today, age_mode=AgeMode.YEAR))
        tariffs.assign(club.person, None, catalog["adult" if adult else "youth"], by=by, since=club.joined_on)
    for period in DepartmentMembership.objects.filter(person_id__in=ids).select_related("person", "department"):
        if period.department.name == "Turnen":
            tariff = catalog["turnen"]
        else:
            age = tariffs.age_for_tariffs(period.person, today, age_mode=AgeMode.YEAR)
            adult = catalog["athletics_adult"].fits_age(age)
            tariff = catalog["athletics_adult" if adult else "athletics_youth"]
        tariffs.assign(period.person, period.department, tariff, by=by, since=period.joined_on)


@own_changes()
def _resign(person: Person, head: User) -> None:
    """Austritt aus dem Verein wie von der Vereinsleitung eingetragen, ohne Eingangsbestätigung
    (``resignation.declare`` würde sie schicken)."""
    today = timezone.localdate()
    left_on = resignation.leave_date(None, today)
    people.leave_club(person, left_on, head)
    joined_on = ClubMembership.objects.get(person=person).joined_on
    found = Resignation.objects.create(
        person=person,
        received_on=today,
        left_on=left_on,
        joined_on=joined_on,
        declared_by=head,
        by_head=True,
        acknowledged_at=timezone.now(),
    )
    mandates.end_for_resignation(found, by=head)
    audit.log(
        Area.MEMBERSHIP,
        "resignation_declare",
        f"Austritt von {person} aus dem Verein zum {left_on:%d.%m.%Y} erklärt",
        actor=head,
        person_id=person.pk,
    )


def _request_data(
    applicant: dict[str, Any], department: Department, club_tariff: Tariff, tariff: Tariff, iban: str, holder: str
) -> dict[str, Any]:
    """Eingaben wie aus dem Antragsformular; in alle Einwilligungen wird eingewilligt."""
    templates = services.consent_templates(club=True, departments=[department])
    return {
        "applicant": {"street": "Musterweg 3", "postal_code": "12345", "city": "Musterstadt", **applicant},
        "club_tariff": club_tariff.pk,
        "departments": {str(department.pk): tariff.pk},
        "consents": {str(template.pk): True for template, _ in templates},
        "mandate": {"holder": holder, "iban": iban, "bic": "", "agreed": True},
        "terms_accepted": True,
    }


def _adult_request(athletics: Department, catalog: dict[str, Tariff]) -> None:
    """Über das Antragsformular gestellt und schon bestätigt (``submit_public`` würde die Bestätigung mailen)."""
    applicant = {
        "first_name": "Hanna",
        "last_name": "Hartmann",
        "birth_date": "1992-04-23",
        "gender": "w",
        "email": "hanna.hartmann@musterstadt.example",
    }
    data = _request_data(
        applicant,
        athletics,
        catalog["adult"],
        catalog["athletics_adult"],
        "DE89370400440532013000",
        "Hanna Hartmann",
    )
    found = services._create(services.prepare(data), status=RequestStatus.SUBMITTED, by=None)
    audit.log(
        Area.MEMBERSHIP,
        "request_create",
        f"{services.request_label(found)} über das Antragsformular eingegangen",
        actor=None,
    )


def _child_request(turnen: Department, catalog: dict[str, Tariff], parent: User) -> None:
    """Petra meldet unter „Ich“ ein weiteres Kind an."""
    applicant = {"first_name": "Lotta", "last_name": "Meyer", "birth_date": "2018-09-02", "gender": "w"}
    data = _request_data(
        applicant, turnen, catalog["youth"], catalog["turnen"], "DE02100500000054540402", "Petra Meyer"
    )
    services.submit_own(None, data, by=parent)


def _rejected_requests(tariff: Tariff) -> None:
    """Abgelehnte Anträge aus dem Antragsformular, heute entschieden (die Löschfrist läuft erst an), ohne Person und
    ohne Bezug zu den Demo-Personen; ohne Mails und Benachrichtigungen."""
    now = timezone.now()
    reason = "Die Gruppe ist voll."
    names = product(REJECTED_LAST_NAMES, REJECTED_FIRST_NAMES)
    for last_name, first_name in islice(names, REJECTED_REQUESTS):
        email = f"{first_name}.{last_name}@example.org".lower()
        found = MembershipRequest.objects.create(
            applicant={"first_name": first_name, "last_name": last_name, "birth_date": "1990-01-15", "email": email},
            email=email,
            status=RequestStatus.REJECTED,
            confirmed_at=now,
            decided_at=now,
            reject_reason=reason,
        )
        RequestItem.objects.create(request=found, tariff=tariff, decision=Decision.REJECTED, reason=reason)
