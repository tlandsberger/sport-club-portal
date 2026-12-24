"""Auskunft (Spec 5.6): feste Abschnitte, keine Geheimnisse, Rechte, PDF, Protokoll und feste Zahl Abfragen."""

from __future__ import annotations

import json
import re
from datetime import date, time, timedelta

import pytest
from allauth.mfa.models import Authenticator
from allauth.usersessions.models import UserSession
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import EmailChange, Invitation, KnownDevice
from portal.accounts.tests.factories import make_user
from portal.billing.models import Claim, ClaimStatus, HourlyRate
from portal.club.models import Club
from portal.core import audit
from portal.core.models import Area, AuditEntry
from portal.events import services as event_services
from portal.events.models import CalendarFeed, EventFavorite, GuestProfile, QuickLink, Schedule, ScheduleTrainer
from portal.events.tests.factories import event_of, function_of, member, occurrence, participation, represent, role
from portal.notifications.models import PushNotificationSubscription, SentNotification
from portal.people.models import DepartmentProfile, FieldDefinition, Person, RoleKind
from portal.privacy import export, pdf, rights
from portal.privacy.models import DeletionSchedule
from portal.shop.tests import factories as shop_factories

pytestmark = pytest.mark.django_db

TODAY = date(2026, 12, 23)
FIRST_SECTIONS = [
    "Person",
    "Vereinsmitgliedschaft",
    "Abteilungen",
    "Abteilungsfelder",
    "Rollen",
    "Vertretungen",
    "Fest eingeteilt",
    "Benutzer",
    "Einladungen",
]
LAST_SECTIONS = ["Bestellungen", "Mitgliedschaft", "Protokoll", "Löschung vorgemerkt"]


def page_url(person: Person, kind: str = "") -> str:
    name = {"": "privacy:export", "pdf": "privacy:export_pdf", "json": "privacy:export_json"}[kind]
    return reverse(name, args=[person.pk])


def rich_person(department, count: int = 1) -> Person:
    """Person mit Daten in jedem Abschnitt; ``count`` Einträge je Liste (für die Abfragezahl)."""
    person = member(department, first="Jürgen", birth=date(1980, 4, 2))
    person.last_name = "Größe"
    person.street, person.city, person.phone = "Am Bach 1", "Musterstadt", "0123 456"
    person.save()
    field = FieldDefinition.objects.create(department=department, label="Riege")
    DepartmentProfile.objects.create(person=person, department=department, values={field.key: "Riege 3"})
    role(person, RoleKind.TRAINER, department)
    parent = member(department, first="Petra")
    represent(parent, person)
    tag = department.pk
    user = make_user(f"juergen{tag}@example.org", person=person)
    function = function_of(department)
    for number in range(count):
        event = event_of(department, title=f"Turnstunde {number}")
        schedule = Schedule.objects.create(
            event=event, weekday=1, start_time=time(17), end_time=time(18), valid_from=date(2026, 1, 1)
        )
        ScheduleTrainer.objects.create(schedule=schedule, person=person, function=function)
        participation(occurrence(event, days=-number - 1), person, function=function, note="Komme später")
        EventFavorite.objects.create(person=person, event=event)
        HourlyRate.objects.create(
            person=person, function=function, valid_from=date(2026, 1, 1) + timedelta(days=number), amount="15.00"
        )
        Claim.objects.create(
            person=person,
            department=department,
            month=date(2020 + number // 12, number % 12 + 1, 1),
            status=ClaimStatus.SUBMITTED,
            submitted_at=timezone.now(),
        )
        Authenticator.objects.create(user=user, type=Authenticator.Type.WEBAUTHN, data={"name": f"Handy {number}"})
        KnownDevice.objects.create(user=user, fingerprint=f"fingerabdruck-{number}", description=f"Firefox {number}")
        PushNotificationSubscription.objects.create(
            user=user, endpoint=f"https://push.example.org/{tag}/{number}", p256dh="p256-geheim", auth="auth-geheim"
        )
        SentNotification.objects.create(key=f"anlass-{tag}-{number}", user=user, kind="test", title=f"Hinweis {number}")
        Invitation.objects.create(person=person, email=user.email)
        audit.log(Area.PEOPLE, "test", f"Eintrag {number}", actor=None, person_id=person.pk)
        shop_factories.make_order(shop_factories.product(department, name=f"Shirt {number}"), person)
    CalendarFeed.objects.create(user=user, person=person)
    DeletionSchedule.objects.create(person=person, unbound_since=TODAY, due_on=TODAY + timedelta(days=90))
    return person


def test_export_contains_all_sections(turnen):
    person = rich_person(turnen)
    user = person.user
    other = member(turnen, first="Otto")
    audit.log(Area.ACCOUNTS, "login", "Angemeldet", actor=user, user_id=user.pk)
    audit.log(Area.PEOPLE, "edit", "Otto geändert", actor=user, person_id=other.pk)

    data = export.collect(person, TODAY)

    events_part = list(event_services.export_person(person))
    assert list(data) == FIRST_SECTIONS + events_part + LAST_SECTIONS
    assert {"Teilnahmen", "Stundensätze", "Abrechnungen", "Erklärungen, Nachweise und Einwilligungen"} <= set(data)
    json.dumps(data)  # maschinenlesbar
    assert data["Person"]["Nachname"] == "Größe" and data["Person"]["Geburtsdatum"] == "1980-04-02"
    assert data["Vereinsmitgliedschaft"]["Eintritt"]
    assert [row["Abteilung"] for row in data["Abteilungen"]] == ["Turnen"]
    assert data["Abteilungsfelder"] == [{"Abteilung": "Turnen", "Feld": "Riege", "Wert": "Riege 3"}]
    assert [row["Rolle"] for row in data["Rollen"]] == ["Übungsleiter"]
    assert data["Vertretungen"][0]["Vertreter"] == "Petra Muster"
    assert data["Fest eingeteilt"][0]["Veranstaltung"] == "Turnstunde 0"
    account = data["Benutzer"]
    assert account["E-Mail"] == user.email
    assert [row["Name"] for row in account["Passkeys"]] == ["Handy 0"]
    assert [row["Gerät"] for row in account["Bekannte Geräte"]] == ["Firefox 0"]
    assert len(account["Geräte für Push-Benachrichtigungen"]) == 1
    assert data["Einladungen"][0]["E-Mail"] == user.email
    texts = [row["Text"] for row in data["Protokoll"]]
    # Einträge über die Person und ihren Benutzer, nicht was sie bei anderen geändert hat
    assert "Eintrag 0" in texts and "Angemeldet" in texts and "Otto geändert" not in texts
    assert [row["Positionen"][0]["Produkt"] for row in data["Bestellungen"]] == ["Shirt 0"]
    assert data["Löschung vorgemerkt"]["Löschung am"] == (TODAY + timedelta(days=90)).isoformat()

    plain = member(turnen, first="Paul", club=False)
    empty = export.collect(plain, TODAY)
    assert empty["Benutzer"] is None and empty["Vereinsmitgliedschaft"] is None
    assert empty["Löschung vorgemerkt"] is None and empty["Teilnahmen"] == [] and empty["Bestellungen"] == []


def test_export_without_secrets(turnen):
    person = rich_person(turnen)
    user = person.user
    user.set_password("Sehr-Geheim-123")
    user.save()
    passkey = Authenticator.objects.filter(user=user).first()
    passkey.data = {"name": "Handy 0", "credential": {"publicKey": "oeffentlicher-schluessel-xyz"}}
    passkey.save()
    profile = GuestProfile.objects.create(person=person, home_club="SV Nachbarort")
    event = event_of(turnen, title="Schnuppern")
    event.guest_token = "anmeldelink-schluessel-abc"
    event.save()
    participation(occurrence(event), person)
    quick = QuickLink.objects.create(code="ABCDEF", event=event)
    change = EmailChange.objects.create(user=user, email="neu@example.org")
    UserSession.objects.create(user=user, ip="192.0.2.1", session_key="sitzungsschluessel-123", user_agent="Firefox")
    secrets = [
        user.password,
        "oeffentlicher-schluessel-xyz",
        "p256-geheim",
        "auth-geheim",
        f"https://push.example.org/{turnen.pk}/0",
        "fingerabdruck-0",
        Invitation.objects.get(person=person).token,
        change.token,
        profile.token,
        CalendarFeed.objects.get(person=person).token,
        event.guest_token,
        quick.code,
        "sitzungsschluessel-123",
    ]

    text = json.dumps(export.collect(person, TODAY), ensure_ascii=False)

    for secret in secrets:
        assert secret and secret not in text, secret
    assert "Handy 0" in text and "SV Nachbarort" in text and "neu@example.org" in text


def test_export_rights(client_for, users, child, athletics_member):
    head, admin, parent = users["club_head"], users["club_admin"], users["parent"]
    assert rights.can_export(head, child) and rights.can_export(admin, athletics_member)
    assert rights.can_export(parent, child) and rights.can_export(parent, parent.person)
    assert rights.can_export(users["trainer"], users["trainer"].person)
    for name in ("turnen_head", "turnen_admin", "trainer", "athletics_member"):
        assert not rights.can_export(users[name], child), name

    for kind in ("", "pdf", "json"):
        assert client_for("club_head").get(page_url(child, kind)).status_code == 200
        assert client_for("club_admin").get(page_url(child, kind)).status_code == 200
        assert client_for("parent").get(page_url(child, kind)).status_code == 200
        assert client_for("athletics_member").get(page_url(athletics_member, kind)).status_code == 200
        # Abteilungen nicht, auch wenn sie die Person sehen: 403; außerhalb der Sicht 404
        assert client_for("turnen_head").get(page_url(child, kind)).status_code == 403
        assert client_for("turnen_admin").get(page_url(child, kind)).status_code == 403
        assert client_for("athletics_member").get(page_url(child, kind)).status_code == 404
        assert client_for("trainer").get(page_url(athletics_member, kind)).status_code == 404

    # Volljährig: der Vertreter lädt die Auskunft nicht mehr
    child.birth_date = date(2000, 1, 1)
    child.save()
    assert not rights.can_export(parent, child)
    # Die Vertretung besteht noch (sie löst der Tagesjob): sichtbar, aber ohne Recht
    assert client_for("parent").get(page_url(child)).status_code == 403
    assert client_for("parent").get(page_url(athletics_member)).status_code == 404

    # „Meine Daten“: Abschnitt für die gewählte Person; Personenseite: Eintrag nur für die Vereinsleitung
    mine = client_for("athletics_member").get(reverse("people:my_data")).text
    assert page_url(athletics_member) in mine and "Auskunft" in mine
    detail = reverse("people:detail", args=[athletics_member.pk])
    assert page_url(athletics_member) in client_for("club_head").get(detail).text
    assert page_url(athletics_member) not in client_for("athletics_member").get(detail).text


def pdf_texts(data: bytes) -> str:
    found = re.findall(rb"\(((?:\\.|[^\\()])*)\)\s*Tj", data, re.DOTALL)
    return "\n".join(re.sub(rb"\\(.)", rb"\1", item, flags=re.DOTALL).decode("cp1252") for item in found)


def test_export_pdf_renders(turnen):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    person = rich_person(turnen, count=40)
    for number in range(150):
        audit.log(Area.PEOPLE, "test", f"Langer Eintrag Nummer {number} mit Ümläuten", actor=None, person_id=person.pk)
    data = export.collect(person, TODAY)

    content = pdf.render(person, data, TODAY, compress=False)

    assert content.startswith(b"%PDF")
    text = pdf_texts(content)
    assert "TSV Musterstadt" in text
    assert "Auskunft für Jürgen Größe, erstellt am 23.12.2026" in text
    assert "Langer Eintrag Nummer 149 mit Ümläuten" in text
    assert "Keine Einträge" in text
    assert len(re.findall(rb"/Type /Page\b", content)) > 3
    assert export.filename(person, TODAY, "pdf") == "auskunft-groesse-2026-12-23.pdf"
    assert export.filename(person, TODAY, "json") == "auskunft-groesse-2026-12-23.json"


def test_export_logged(client_for, users, child):
    head = users["club_head"]
    before = AuditEntry.objects.count()

    page = client_for("club_head").get(page_url(child))
    document = client_for("club_head").get(page_url(child, "pdf"))
    data = client_for("parent").get(page_url(child, "json"))

    assert page.status_code == document.status_code == data.status_code == 200
    assert "Auskunft für Kim Beispiel" in page.text and "Als PDF" in page.text and "Als JSON" in page.text
    assert "Keine Einträge" in page.text
    today = timezone.localdate().isoformat()
    for response, ext in ((document, "pdf"), (data, "json")):
        assert response["Content-Disposition"] == f'attachment; filename="auskunft-beispiel-{today}.{ext}"'
        assert "no-store" in response["Cache-Control"]
    assert document["Content-Type"] == "application/pdf" and document.content.startswith(b"%PDF")
    assert json.loads(data.content)["Person"]["Vorname"] == "Kim"
    entries = list(AuditEntry.objects.order_by("pk")[before:])
    assert [entry.summary for entry in entries] == [
        "Auskunft abgerufen (Seite)",
        "Auskunft abgerufen (PDF)",
        "Auskunft abgerufen (JSON)",
    ]
    assert all(entry.person_id == child.pk and entry.area == Area.PRIVACY for entry in entries)
    assert [entry.actor_id for entry in entries] == [head.pk, head.pk, users["parent"].pk]
    # Ein abgelehnter Abruf wird nicht protokolliert
    client_for("turnen_head").get(page_url(child))
    assert AuditEntry.objects.count() == before + 3


def test_export_query_count(turnen, athletics):
    small = rich_person(turnen, count=1)
    large = rich_person(athletics, count=4)

    with CaptureQueriesContext(connection) as few:
        export.collect(small, TODAY)
    with CaptureQueriesContext(connection) as many:
        export.collect(large, TODAY)

    assert len(many) == len(few)


# Fix-Runde 1


def test_export_pdf_long_cells_and_foreign_characters(turnen):
    person = rich_person(turnen)
    person.first_name = "Łukasz"
    person.save()
    long_note = "Sehr lange Bemerkung " * 50  # gut 1000 Zeichen
    occ = occurrence(event_of(turnen, title="Langer Hinweis"), days=-30)
    participation(occ, person, note=f"{long_note} 🎉", answers={"q1": "Antwort " * 80})
    data = export.collect(person, TODAY)

    content = pdf.render(person, data, TODAY, compress=False)

    text = " ".join(pdf_texts(content).split())
    assert "Auskunft für Lukasz Größe" in text
    # Nichts gekürzt: der ganze Hinweis steht im PDF
    assert text.count("Sehr lange Bemerkung") == 50


def test_text_with_invalid_date_like_value():
    assert export.text("2024-13-01") == "2024-13-01"
    assert export.text("2024-02-30T10:00") == "2024-02-30T10:00"
    assert export.text("2024-02-03") == "03.02.2024"


# Mitgliedschaft


def test_export_membership_full_iban_only_for_allowed(client_for, users, child):
    """Die eigene volle IBAN steht in der Auskunft; Vereinsadministratoren sehen sie nur maskiert (wie überall)."""
    from portal.membership.models import Mandate, MandateKind

    mandate = Mandate(person=child, reference="M-2026-00001", granted_on=date(2026, 1, 1), kind=MandateKind.PAPER)
    mandate.set_bank("Petra Muster", "DE89370400440532013000")
    mandate.save()

    data = export.collect(child, TODAY, viewer=users["parent"])
    assert data["Mitgliedschaft"]["SEPA-Mandate"][0]["IBAN"] == "DE89370400440532013000"
    assert export.collect(child, TODAY)["Mitgliedschaft"]["SEPA-Mandate"][0]["IBAN"] == "•••• 3000"

    for name, full in (("club_head", True), ("parent", True), ("club_admin", False)):
        for kind in ("", "json"):
            text = client_for(name).get(page_url(child, kind)).content.decode()
            assert ("DE89370400440532013000" in text) is full, (name, kind)
            assert "3000" in text
    page = client_for("parent").get(page_url(child)).text
    assert "Mitgliedschaft" in page and "SEPA-Mandate" in page and "M-2026-00001" in page


def test_export_log_marks_full_iban(client_for, users, child):
    from portal.membership.models import Mandate, MandateKind

    before = AuditEntry.objects.count()
    client_for("parent").get(page_url(child))  # ohne Mandat: kein Zusatz
    mandate = Mandate(person=child, reference="M-2026-00001", granted_on=date(2026, 1, 1), kind=MandateKind.PAPER)
    mandate.set_bank("Petra Muster", "DE89370400440532013000")
    mandate.save()
    client_for("parent").get(page_url(child, "json"))
    client_for("club_admin").get(page_url(child, "pdf"))  # maskiert: kein Zusatz

    assert [entry.summary for entry in AuditEntry.objects.order_by("pk")[before:]] == [
        "Auskunft abgerufen (Seite)",
        "Auskunft abgerufen (JSON) (mit voller IBAN)",
        "Auskunft abgerufen (PDF)",
    ]
