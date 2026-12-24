"""Mitgliedsantrag: öffentliches Antragsformular „Mitglied werden“ mit Bestätigung per Mail und Antrag unter „Ich“."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.accounts.tests.factories import make_user
from portal.club.models import Club
from portal.compliance import catalog
from portal.core.models import AuditEntry
from portal.membership import services
from portal.membership.mandates_validation import mask_iban, normalize_bic, normalize_iban
from portal.membership.models import (
    Decision,
    MembershipRequest,
    MembershipSettings,
    RequestStatus,
    Tariff,
)
from portal.people.models import ClubMembership, Person

pytestmark = pytest.mark.django_db

IBAN = "DE89370400440532013000"
ADULT = date(1990, 4, 1)


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    """Mails nach dem Commit sofort verschicken (die Tests laufen in einer Transaktion)."""
    from django.db import transaction

    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


def _data(open_club, **over):
    data = {
        "applicant": {
            "first_name": "Erika",
            "last_name": "Neu",
            "birth_date": ADULT,
            "gender": "",
            "street": "Hauptstraße 1",
            "postal_code": "12345",
            "city": "Musterstadt",
            "country": "",
            "email": "erika@example.org",
            "phone": "",
        },
        "guardian": None,
        "club_tariff": open_club["adult"].pk,
        "departments": {},
        "consents": {},
        "mandate": {"holder": "Erika Neu", "iban": "de89 3704 0044 0532 0130 00", "bic": "", "agreed": True},
        "terms_accepted": True,
        "website": "",
    }
    data.update(over)
    return data


def _other(open_club, number, **over):
    """Antrag mit eigener Kontaktadresse (je Adresse höchstens drei unbestätigte Anträge in 24 Stunden)."""
    return _data(open_club, applicant=_data(open_club)["applicant"] | {"email": f"p{number}@example.org"}, **over)


def _confirm_url(message) -> str:
    found = re.search(r"https?://[^\s]+/mitglied-werden/bestaetigen/[^\s/]+/", message.body)
    assert found, message.body
    return found.group(0)


# IBAN


def test_iban_validation():
    assert normalize_iban("de89 3704 0044 0532 0130 00") == IBAN
    assert normalize_iban("AT61 1904 3002 3457 3201") == "AT611904300234573201"
    for wrong in ("DE88370400440532013000", "DE8937040044053201300", "XX89370400440532013000", "1234", ""):
        with pytest.raises(ValidationError):
            normalize_iban(wrong)
    assert mask_iban(IBAN) == "•••• 3000"
    assert normalize_bic(" cobade ffxxx ") == "COBADEFFXXX"
    assert normalize_bic("") == ""
    with pytest.raises(ValidationError):
        normalize_bic("COBA")


# Öffentliches Formular


def test_public_form_off_shows_notice(open_club):
    stored = MembershipSettings.load()
    stored.accepting = False
    stored.save()
    page = Client().get(reverse("membership_apply"))
    assert "Zurzeit nehmen wir keine Anträge über das Portal an." in page.text
    assert "verein@example.org" in page.text
    with pytest.raises(ValidationError):
        services.submit_public(_data(open_club), ip="1.2.3.4")
    # Eingeschaltet, aber eine Voraussetzung fehlt inzwischen: wie ausgeschaltet.
    stored.accepting = True
    stored.save()
    club = Club.load()
    club.privacy_url = ""
    club.save()
    assert not services.accepting()
    assert "Zurzeit nehmen wir keine Anträge über das Portal an." in Client().get(reverse("membership_apply")).text
    club.privacy_url = "https://example.org/datenschutz"
    club.save()
    assert services.accepting()
    assert "Zurzeit nehmen wir" not in Client().get(reverse("membership_apply")).text


def test_submit_public_creates_draft_and_sends_link(open_club, turnen):
    mandate = {"holder": "Kontoinhaberin Beispiel", "iban": IBAN, "bic": "", "agreed": True}
    data = _data(open_club, departments={turnen.pk: open_club["turnen"].pk}, mandate=mandate)
    found = services.submit_public(data, ip="1.2.3.4")
    assert found.status == RequestStatus.DRAFT and found.person is None and found.confirm_token
    assert [(item.department, item.tariff) for item in found.items.all()] == [
        (None, open_club["adult"]),
        (turnen, open_club["turnen"]),
    ]
    assert {item.decision for item in found.items.all()} == {Decision.PENDING}
    assert found.applicant["birth_date"] == "1990-04-01" and found.email == "erika@example.org"
    assert "DE98ZZZ09999999999" in found.mandate_text and "{Gläubiger-ID}" not in found.mandate_text
    assert found.mandate_agreed_at is not None
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["erika@example.org"]
    assert found.confirm_token in message.body
    for text in (message.body, message.alternatives[0][0]):
        assert IBAN not in text and "3000" not in text and "Kontoinhaberin" not in text


def test_mandate_encrypted_in_db(open_club):
    found = services.submit_public(_data(open_club), ip="1.2.3.4")
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM membership_membershiprequest WHERE id = %s", [found.pk])
        row = " ".join(str(value) for value in cursor.fetchone())
    assert IBAN not in row and "Erika Neu" not in row
    assert found.bank() == ("Erika Neu", IBAN)
    assert services.masked_iban(found) == "•••• 3000"


def test_mandate_undecryptable_is_reported(open_club, settings):
    found = services.submit_public(_data(open_club), ip="1.2.3.4")
    settings.SECRET_KEY = "ein-anderer-schluessel"
    assert services.masked_iban(found) == services.BANK_UNREADABLE


def test_rate_limit_and_honeypot(open_club):
    spam = services.submit_public(_data(open_club, website="http://spam.example"), ip="1.2.3.4")
    assert spam.pk is None
    assert not MembershipRequest.objects.exists() and not mail.outbox
    for number in range(services.REQUEST_LIMIT):
        services.submit_public(_other(open_club, number), ip="1.2.3.4")
    with pytest.raises(services.RequestLimitError):
        services.submit_public(_other(open_club, 10), ip="1.2.3.4")
    assert MembershipRequest.objects.count() == services.REQUEST_LIMIT
    services.submit_public(_other(open_club, 11), ip="5.6.7.8")
    # Nach einer Stunde geht es wieder.
    MembershipRequest.objects.update(created_at=timezone.now() - timedelta(hours=1, minutes=1))
    assert services.submit_public(_other(open_club, 12), ip="1.2.3.4").pk is not None
    assert "1.2.3.4" not in " ".join(MembershipRequest.objects.values_list("ip_hash", flat=True))


def test_confirm_link_once_and_expired(open_club):
    found = services.submit_public(_data(open_club), ip="1.2.3.4")
    url = _confirm_url(mail.outbox[0])
    path = url.split("://", 1)[1].split("/", 1)[1]
    path = "/" + path
    client = Client()
    # GET bestätigt nicht (Mail-Scanner), zeigt nur den Knopf.
    page = client.get(path)
    assert page.status_code == 200 and "Antrag bestätigen" in page.text
    found.refresh_from_db()
    assert found.status == RequestStatus.DRAFT
    done = client.post(path)
    assert done.status_code == 200 and "Dein Mitgliedsantrag ist eingegangen" in done.text
    found.refresh_from_db()
    assert found.status == RequestStatus.SUBMITTED and found.confirmed_at is not None
    again = client.post(path)
    assert again.status_code == 200 and "schon bestätigt" in again.text
    assert MembershipRequest.objects.count() == 1
    assert AuditEntry.objects.filter(action="request_confirm").count() == 1
    assert services.confirm(found.confirm_token) == found
    # Abgelaufen
    late = services.submit_public(_data(open_club), ip="1.2.3.4")
    MembershipRequest.objects.filter(pk=late.pk).update(created_at=timezone.now() - timedelta(days=7, minutes=1))
    assert services.confirm(late.confirm_token) is None
    expired = client.post(reverse("membership_apply_confirm", args=[late.confirm_token]))
    assert expired.status_code == 404 and "abgelaufen" in expired.text
    late.refresh_from_db()
    assert late.status == RequestStatus.DRAFT
    assert services.confirm("unbekannt") is None
    assert services.confirm("") is None
    assert client.get(reverse("membership_apply_confirm", args=["unbekannt"])).status_code == 404


def test_minor_requires_guardian(open_club):
    child = {**_data(open_club)["applicant"], "birth_date": date(2015, 5, 1), "email": ""}
    with pytest.raises(ValidationError) as problem:
        services.submit_public(_data(open_club, applicant=child, club_tariff=open_club["youth"].pk), ip="1.2.3.4")
    assert services.GUARDIAN_MISSING in problem.value.messages
    guardian = {"first_name": "Gerd", "last_name": "Neu", "email": "gerd@example.org", "phone": ""}
    found = services.submit_public(
        _data(open_club, applicant=child, guardian=guardian, club_tariff=open_club["youth"].pk), ip="1.2.3.4"
    )
    assert found.email == "gerd@example.org" and found.guardian["first_name"] == "Gerd"
    assert mail.outbox[0].to == ["gerd@example.org"]
    # Nur passende Tarife: Erwachsenentarif für ein Kind nicht.
    with pytest.raises(ValidationError):
        services.submit_public(_data(open_club, applicant=child, guardian=guardian), ip="1.2.3.4")


def test_adult_needs_no_guardian_but_email(open_club):
    adult = {**_data(open_club)["applicant"], "email": ""}
    with pytest.raises(ValidationError):
        services.submit_public(_data(open_club, applicant=adult), ip="1.2.3.4")
    guardian = {"first_name": "Gerd", "last_name": "Neu", "email": "gerd@example.org", "phone": ""}
    found = services.submit_public(_data(open_club, guardian=guardian), ip="1.2.3.4")
    assert found.guardian is None and found.email == "erika@example.org"


def test_department_requires_club(open_club, turnen):
    with pytest.raises(ValidationError) as problem:
        services.submit_public(
            _data(open_club, club_tariff=None, departments={turnen.pk: open_club["turnen"].pk}), ip="1.2.3.4"
        )
    assert services.DEPARTMENT_NEEDS_CLUB in problem.value.messages
    with pytest.raises(ValidationError):
        services.submit_public(_data(open_club, club_tariff=None), ip="1.2.3.4")
    assert not MembershipRequest.objects.exists()


def test_mandate_and_terms_required(open_club):
    for over in (
        {"mandate": {"holder": "Erika Neu", "iban": "DE00370400440532013000", "bic": "", "agreed": True}},
        {"mandate": {"holder": "", "iban": IBAN, "bic": "", "agreed": True}},
        {"mandate": {"holder": "Erika Neu", "iban": IBAN, "bic": "", "agreed": False}},
        {"terms_accepted": False},
    ):
        with pytest.raises(ValidationError):
            services.submit_public(_data(open_club, **over), ip="1.2.3.4")
    assert not MembershipRequest.objects.exists()


def _consent_template(department, audience, name):
    template = catalog.create_template(department, {"kind": "consent", "name": name, "audience": [audience]}, None)
    catalog.add_version(template, f"Text {name}", False, None)
    return template


def test_consents_for_club_and_chosen_departments(open_club, turnen, athletics):
    photos = _consent_template(None, "club_members", "Fotos")
    gym = _consent_template(turnen, "department_members", "Turnfotos")
    _consent_template(athletics, "department_members", "Laufbilder")
    _consent_template(None, "trainers", "Nur Übungsleiter")
    assert [t.name for t, _ in services.consent_templates(club=True, departments=[])] == ["Fotos"]
    assert [t.name for t, _ in services.consent_templates(club=True, departments=[turnen])] == ["Fotos", "Turnfotos"]
    assert [t.name for t, _ in services.consent_templates(club=False, departments=[turnen])] == ["Turnfotos"]
    data = _data(open_club, departments={turnen.pk: open_club["turnen"].pk}, consents={photos.pk: True})
    with pytest.raises(ValidationError):
        services.submit_public(data, ip="1.2.3.4")
    data["consents"] = {photos.pk: True, gym.pk: False}
    found = services.submit_public(data, ip="1.2.3.4")
    assert sorted((row["template"], row["number"], row["granted"]) for row in found.consents) == sorted(
        [(photos.pk, 1, True), (gym.pk, 1, False)]
    )


# Durch das Formular (ohne JavaScript)


def _walk_public(client, open_club, email="erika@example.org", ip="1.2.3.4"):
    url = reverse("membership_apply")
    first = client.get(url)
    assert first.status_code == 200 and 'name="first_name"' in first.text
    person = {
        "step": "person",
        "action": "next",
        "first_name": "Erika",
        "last_name": "Neu",
        "birth_date": "1990-04-01",
        "street": "Hauptstraße 1",
        "postal_code": "12345",
        "city": "Musterstadt",
        "email": email,
    }
    page = client.post(url, person, REMOTE_ADDR=ip, follow=True)
    assert 'name="club_tariff"' in page.text, page.text
    assert "Jugend" not in page.text  # nur passende Tarife
    page = client.post(
        url, {"step": "memberships", "action": "next", "club_tariff": open_club["adult"].pk}, follow=True
    )
    assert 'name="iban"' in page.text, page.text  # ohne Einwilligungs-Vorlagen kein Schritt „Einwilligungen“
    mandate = {"step": "mandate", "action": "next", "account_holder": "Erika Neu", "iban": IBAN, "agreed": "on"}
    page = client.post(url, mandate, follow=True)
    assert "Zusammenfassung" in page.text and "•••• 3000" in page.text and IBAN not in page.text
    assert "Kündigung zum Quartal." in page.text and "https://example.org/datenschutz" in page.text
    return client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"}, REMOTE_ADDR=ip)


def test_public_wizard_creates_draft(open_club):
    client = Client()
    done = _walk_public(client, open_club)
    assert done.status_code == 200 and "Bitte bestätige" in done.text
    found = MembershipRequest.objects.get()
    assert found.status == RequestStatus.DRAFT and found.bank() == ("Erika Neu", IBAN)
    assert len(mail.outbox) == 1
    # Sitzung geleert: Das Formular beginnt von vorn, ohne Bankdaten im Klartext.
    assert IBAN not in str(dict(client.session))
    assert 'name="first_name"' in client.get(reverse("membership_apply")).text


def test_public_wizard_back_and_errors(open_club):
    client = Client()
    url = reverse("membership_apply")
    page = client.post(url, {"step": "person", "action": "next", "first_name": "Erika"})
    assert page.status_code == 200 and 'name="first_name"' in page.text and "alert" in page.text
    data = {
        "step": "person",
        "action": "next",
        "first_name": "Erika",
        "last_name": "Neu",
        "birth_date": "1990-04-01",
        "street": "Hauptstraße 1",
        "postal_code": "12345",
        "city": "Musterstadt",
        "email": "erika@example.org",
    }
    client.post(url, data)
    back = client.post(url, {"step": "memberships", "action": "back"}, follow=True)
    assert 'value="Erika"' in back.text
    # Veraltete Seite (Schritt passt nicht): zurück zum aktuellen Schritt, nichts gespeichert
    assert client.post(url, {"step": "memberships", "action": "next", "club_tariff": "1"}).status_code == 302
    client.post(url, data)
    page = client.post(url, {"step": "memberships", "action": "next", "club_tariff": "9999"})
    assert 'name="club_tariff"' in page.text and "alert" in page.text
    page = client.post(
        url, {"step": "memberships", "action": "next", "club_tariff": open_club["adult"].pk}, follow=True
    )
    page = client.post(
        url, {"step": "mandate", "action": "next", "account_holder": "E", "iban": "DE00", "agreed": "on"}
    )
    assert "IBAN" in page.text and 'name="iban"' in page.text
    assert not MembershipRequest.objects.exists()


def test_public_wizard_honeypot_pretends_success(open_club):
    client = Client()
    url = reverse("membership_apply")
    _walk_public(client, open_club)
    MembershipRequest.objects.all().delete()
    mail.outbox.clear()
    client = Client()
    # Bis zur Zusammenfassung, dann mit ausgefülltem Honeypot
    page = _walk_public_until_summary(client, open_club)
    assert "Zusammenfassung" in page.text
    done = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on", "website": "x"})
    assert done.status_code == 200 and "Bitte bestätige" in done.text
    assert not MembershipRequest.objects.exists() and not mail.outbox


def _walk_public_until_summary(client, open_club):
    url = reverse("membership_apply")
    client.post(
        url,
        {
            "step": "person",
            "action": "next",
            "first_name": "Erika",
            "last_name": "Neu",
            "birth_date": "1990-04-01",
            "street": "Hauptstraße 1",
            "postal_code": "12345",
            "city": "Musterstadt",
            "email": "erika@example.org",
        },
    )
    client.post(url, {"step": "memberships", "action": "next", "club_tariff": open_club["adult"].pk})
    return client.post(
        url,
        {"step": "mandate", "action": "next", "account_holder": "Erika Neu", "iban": IBAN, "agreed": "on"},
        follow=True,
    )


def test_public_wizard_rate_limit_message(open_club):
    for number in range(services.REQUEST_LIMIT):
        services.submit_public(_other(open_club, number), ip="1.2.3.4")
    page = _walk_public(Client(), open_club)
    assert page.status_code == 200 and services.TOO_MANY in page.text


def test_no_existence_leak(open_club, person_in_club):
    person_in_club.email = "bekannt@example.org"
    person_in_club.save()
    make_user("bekannt@example.org", person=person_in_club)
    known = _walk_public(Client(), open_club, email="bekannt@example.org", ip="1.1.1.1")
    unknown = _walk_public(Client(), open_club, email="unbekannt@example.org", ip="2.2.2.2")
    assert known.status_code == unknown.status_code == 200
    strip = re.compile(r'name="csrfmiddlewaretoken" value="[^"]*"')
    assert strip.sub("", known.text) == strip.sub("", unknown.text)
    assert [message.subject for message in mail.outbox] == [mail.outbox[0].subject] * 2
    assert mail.outbox[0].body.replace(_confirm_url(mail.outbox[0]), "") == mail.outbox[1].body.replace(
        _confirm_url(mail.outbox[1]), ""
    )
    assert MembershipRequest.objects.filter(person__isnull=True).count() == 2


# Unter „Ich“


def _adult(person):
    person.birth_date = ADULT
    person.save()
    return person


def test_existing_member_requests_department_only(open_club, users, turnen):
    member = _adult(users["athletics_member"].person)
    data = _data(open_club, departments={turnen.pk: open_club["turnen"].pk})
    found = services.submit_own(member, data, by=users["athletics_member"])
    assert found.person == member and found.status == RequestStatus.SUBMITTED and found.confirmed_at is not None
    assert [(item.department, item.tariff) for item in found.items.all()] == [(turnen, open_club["turnen"])]
    assert found.submitted_by == users["athletics_member"] and found.guardian is None
    assert found.applicant["first_name"] == member.first_name  # Daten der Person, nicht aus dem Formular
    assert not mail.outbox  # keine Bestätigung per Mail nötig
    assert ClubMembership.objects.filter(person=member).count() == 1
    assert AuditEntry.objects.filter(action="request_submit", person_id=member.pk).exists()
    # Nur Verein ohne Abteilung ergibt für ein Vereinsmitglied keinen Antrag
    with pytest.raises(ValidationError):
        services.submit_own(member, _data(open_club), by=users["athletics_member"])
    # Schon Mitglied der Abteilung: nicht noch einmal
    athletics = member.department_memberships.get().department
    tariff = Tariff.objects.create(department=athletics, name="Lauf", amount=Decimal("3"), interval="monthly")
    with pytest.raises(ValidationError):
        services.submit_own(
            member, _data(open_club, departments={athletics.pk: tariff.pk}), by=users["athletics_member"]
        )


def test_open_request_not_twice(open_club, users, turnen):
    member = _adult(users["athletics_member"].person)
    data = _data(open_club, departments={turnen.pk: open_club["turnen"].pk})
    services.submit_own(member, data, by=users["athletics_member"])
    with pytest.raises(ValidationError) as problem:
        services.submit_own(member, data, by=users["athletics_member"])
    assert "offenen Mitgliedsantrag" in problem.value.messages[0]


def test_minor_with_login_cannot_submit_own(open_club, users, child):
    child_user = make_user("kim@example.org", person=child)
    data = _data(open_club, club_tariff=None, departments={})
    with pytest.raises(PermissionDenied):
        services.submit_own(child, data, by=child_user)
    client = Client()
    client.force_login(child_user)
    page = client.get(reverse("my_membership_apply"))
    assert page.status_code == 200
    assert "Person, die dich vertritt" in page.text and 'name="whom"' not in page.text
    assert (
        client.post(reverse("my_membership_apply"), {"step": "whom", "action": "next", "whom": child.pk}).status_code
        == 403
    )


def test_representative_applies_for_child_department(open_club, users, child, athletics):
    tariff = Tariff.objects.create(department=athletics, name="Lauf", amount=Decimal("3"), interval="monthly")
    data = _data(open_club, departments={athletics.pk: tariff.pk})
    found = services.submit_own(child, data, by=users["parent"])
    parent = users["parent"].person
    assert found.person == child and found.guardian["last_name"] == parent.last_name
    assert found.email == users["parent"].email
    # Fremde Person
    with pytest.raises(PermissionDenied):
        services.submit_own(child, data, by=users["athletics_member"])


def test_representative_applies_for_new_child(open_club, users):
    child = {**_data(open_club)["applicant"], "first_name": "Ben", "birth_date": date(2016, 1, 1), "email": ""}
    found = services.submit_own(
        None, _data(open_club, applicant=child, club_tariff=open_club["youth"].pk), by=users["parent"]
    )
    assert found.person is None and found.applicant["first_name"] == "Ben"
    assert found.guardian["email"] == users["parent"].email and found.email == users["parent"].email
    adult = {**child, "birth_date": ADULT}
    with pytest.raises(ValidationError):
        services.submit_own(None, _data(open_club, applicant=adult), by=users["parent"])


def test_my_apply_wizard_for_child(open_club, users, child, athletics, client_for):
    tariff = Tariff.objects.create(department=athletics, name="Lauf", amount=Decimal("3"), interval="monthly")
    client = client_for("parent")
    url = reverse("my_membership_apply")
    page = client.get(url)
    assert page.status_code == 200 and f'value="{child.pk}"' in page.text
    page = client.post(url, {"step": "whom", "action": "next", "whom": child.pk}, follow=True)
    # Kind ist Vereinsmitglied und in Turnen: nur Leichtathletik angeboten
    assert f'name="department_{athletics.pk}"' in page.text and 'name="club_tariff"' not in page.text
    assert "Turnen" not in page.text.split("<form", 1)[1].split("</form>", 1)[0]
    page = client.post(url, {"step": "memberships", "action": "next", f"department_{athletics.pk}": tariff.pk})
    page = client.post(
        url, {"step": "mandate", "action": "next", "account_holder": "Pat Muster", "iban": IBAN, "agreed": "on"}
    )
    done = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    assert done.status_code == 302 and done.url == reverse("my_membership")
    found = MembershipRequest.objects.get()
    assert found.person == child and found.status == RequestStatus.SUBMITTED
    listing = client.get(reverse("my_membership"))
    assert "Mitgliedsantrag" in listing.text and "eingegangen" in listing.text and "Leichtathletik" in listing.text


def test_my_apply_for_foreign_person_403_or_404(open_club, users, client_for, athletics_member):
    client = client_for("parent")
    page = client.post(reverse("my_membership_apply"), {"step": "whom", "action": "next", "whom": athletics_member.pk})
    assert page.status_code == 404


def test_my_apply_closed(users, client_for):
    page = client_for("parent").get(reverse("my_membership_apply"))
    assert page.status_code == 200 and "Zurzeit nehmen wir keine Anträge über das Portal an." in page.text


def test_menu_and_page_when_accepting(open_club, users, client_for):
    from portal.membership import rights

    head = users["club_head"]
    assert rights.has_membership_page(head)  # nimmt Anträge an: jeder Benutzer kann beantragen
    page = client_for("club_head").get(reverse("my_membership"))
    assert page.status_code == 200 and reverse("my_membership_apply") in page.text
    stored = MembershipSettings.load()
    stored.accepting = False
    stored.save()
    assert not rights.has_membership_page(head)


def test_club_requests_tab_lists_submitted(open_club, users, client_for, turnen):
    services.submit_public(_data(open_club), ip="1.2.3.4")  # unbestätigt: nicht in der Liste
    member = _adult(users["athletics_member"].person)
    services.submit_own(
        member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=users["athletics_member"]
    )
    page = client_for("club_admin").get(reverse("membership_requests"))
    assert member.display_name in page.text and "Erika" not in page.text and IBAN not in page.text
    assert client_for("turnen_head").get(reverse("membership_requests")).status_code == 404
    assert Person.objects.filter(first_name="Erika").count() == 0


# Fix-Runde 1


def _person_step(client, url=None):
    return client.post(
        url or reverse("membership_apply"),
        {
            "step": "person",
            "action": "next",
            "first_name": "Erika",
            "last_name": "Neu",
            "birth_date": "1990-04-01",
            "street": "Hauptstraße 1",
            "postal_code": "12345",
            "city": "Musterstadt",
            "email": "erika@example.org",
        },
    )


def _age_state(client, key, seconds):
    session = client.session
    state = dict(session[key])
    state["at"] -= seconds
    session[key] = state
    session.save()


def test_public_form_state_expires_after_two_hours(open_club):
    client = Client()
    _person_step(client)
    assert client.session.get_expiry_age() <= services.FORM_STATE_MAX_AGE
    assert 'name="club_tariff"' in client.get(reverse("membership_apply")).text
    _age_state(client, "membership_apply", services.FORM_STATE_MAX_AGE + 1)
    page = client.get(reverse("membership_apply"))
    assert 'name="first_name"' in page.text and 'value="Erika"' not in page.text
    assert "älter als 2 Stunden" in page.text
    assert "membership_apply" not in client.session


def test_own_form_state_expires_without_shortening_login(open_club, users, client_for, child):
    client = client_for("parent")
    url = reverse("my_membership_apply")
    client.post(url, {"step": "whom", "action": "next", "whom": child.pk})
    assert client.session.get_expiry_age() > services.FORM_STATE_MAX_AGE
    assert "membership_apply_own" in client.session
    _age_state(client, "membership_apply_own", services.FORM_STATE_MAX_AGE + 1)
    page = client.get(url)
    assert 'name="whom"' in page.text and "älter als 2 Stunden" in page.text
    assert client.session.get_expiry_age() > services.FORM_STATE_MAX_AGE
    assert "_auth_user_id" in client.session


def test_expired_form_sessions_removed_by_daily_jobs(db, monkeypatch):
    """Abgelaufene Sitzungen (mit Zwischenständen des Antragsformulars) löscht der vorhandene tägliche Job."""
    from django.contrib.sessions.backends.db import SessionStore
    from django.contrib.sessions.models import Session

    from portal.core import scheduler

    monkeypatch.setattr(scheduler.backup, "create_backup", lambda today: None)
    monkeypatch.setattr(scheduler, "_daily", [])
    old = SessionStore()
    old["membership_apply"] = {"applicant": {"first_name": "Erika"}}
    old.create()
    fresh = SessionStore()
    fresh.create()
    Session.objects.filter(session_key=old.session_key).update(expire_date=timezone.now() - timedelta(seconds=1))
    scheduler.run_daily_jobs(timezone.localdate())
    assert list(Session.objects.values_list("session_key", flat=True)) == [fresh.session_key]


def test_iban_and_creditor_id_only_ascii():
    from portal.membership.config import normalize_creditor_id

    with pytest.raises(ValidationError):
        normalize_iban("DE８９370400440532013000")
    with pytest.raises(ValidationError):
        normalize_iban("DE89３７0400440532013000")
    with pytest.raises(ValidationError):
        normalize_creditor_id("DE９８ZZZ09999999999")


def test_stale_consent_version_goes_back(open_club):
    photos = _consent_template(None, "club_members", "Fotos")
    client = Client()
    url = reverse("membership_apply")
    _person_step(client)
    client.post(url, {"step": "memberships", "action": "next", "club_tariff": open_club["adult"].pk})
    page = client.get(url)
    assert "Text Fotos" in page.text and f'name="version_{photos.pk}"' in page.text
    client.post(url, {"step": "consents", "action": "next", f"consent_{photos.pk}": "yes"})
    client.post(url, {"step": "mandate", "action": "next", "account_holder": "Erika Neu", "iban": IBAN, "agreed": "on"})
    catalog.add_version(photos, "Neuer Text Fotos", True, None)
    page = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    assert page.status_code == 200 and services.CONSENTS_CHANGED in page.text
    assert "Neuer Text Fotos" in page.text and 'name="consent_' in page.text
    assert not MembershipRequest.objects.exists()
    client.post(url, {"step": "consents", "action": "next", f"consent_{photos.pk}": "no"})
    client.post(url, {"step": "mandate", "action": "next", "account_holder": "Erika Neu", "iban": IBAN, "agreed": "on"})
    client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    found = MembershipRequest.objects.get()
    assert found.consents[0]["number"] == 2 and found.consents[0]["granted"] is False
    # Direkt im Service
    data = _data(open_club, consents={photos.pk: True}, consent_versions={photos.pk: 1})
    with pytest.raises(services.StaleError):
        services.submit_public(data, ip="9.9.9.9")


def test_stale_mandate_text_goes_back(open_club):
    client = Client()
    url = reverse("membership_apply")
    page = _walk_public_until_summary(client, open_club)
    assert "Zusammenfassung" in page.text
    stored = MembershipSettings.load()
    stored.mandate_text = "Neuer Mandatstext für {Verein}."
    stored.save()
    page = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    assert page.status_code == 200 and services.MANDATE_TEXT_CHANGED in page.text
    assert "Neuer Mandatstext" in page.text and 'name="iban"' in page.text
    assert not MembershipRequest.objects.exists()
    mandate = {"holder": "Erika Neu", "iban": IBAN, "bic": "", "agreed": True, "text_hash": "veraltet"}
    with pytest.raises(services.StaleError):
        services.submit_public(_data(open_club, mandate=mandate), ip="9.9.9.9")


def _unfit_cases(open_club, turnen, athletics):
    athletics_tariff = Tariff.objects.create(department=athletics, name="Lauf", amount=Decimal("3"), interval="monthly")
    inactive = Tariff.objects.create(name="Alt", amount=Decimal("1"), interval="yearly", is_active=False)
    return [
        ({"club_tariff": open_club["youth"].pk}, services.TARIFF_UNFIT),  # Alter passt nicht
        ({"club_tariff": inactive.pk}, services.TARIFF_UNFIT),  # inaktiv
        ({"club_tariff": open_club["turnen"].pk}, services.TARIFF_UNFIT),  # Abteilungstarif als Vereinstarif
        ({"departments": {turnen.pk: athletics_tariff.pk}}, services.TARIFF_UNFIT),  # fremde Abteilung
    ]


def test_tariff_unfit_and_department_unavailable(open_club, turnen, athletics, users):
    """Über das öffentliche Formular und unter „Ich“ (Vereinsleiter ohne Vereinsmitgliedschaft, volljährig)."""
    cases = _unfit_cases(open_club, turnen, athletics)
    lonely = type(turnen).objects.create(name="Ohne Tarif", position=3)
    gone = Tariff.objects.create(
        department=lonely, name="Weg", amount=Decimal("2"), interval="monthly", is_active=False
    )
    cases.append(({"departments": {lonely.pk: gone.pk}}, services.DEPARTMENT_UNAVAILABLE))  # ohne aktiven Tarif
    lauf = Tariff.objects.get(department=athletics)
    athletics.is_active = False
    athletics.save()
    cases.append(({"departments": {athletics.pk: lauf.pk}}, services.DEPARTMENT_UNAVAILABLE))  # inaktiv
    head = users["club_head"]
    applicant = _adult(head.person)
    for over, message in cases:
        with pytest.raises(ValidationError) as problem:
            services.submit_public(_data(open_club, **over), ip="1.2.3.4")
        assert message in problem.value.messages, over
        with pytest.raises(ValidationError) as problem:
            services.submit_own(applicant, _data(open_club, **over), by=head)
        assert message in problem.value.messages, over
    assert not MembershipRequest.objects.exists()


def test_double_submit_creates_one_request(open_club, monkeypatch):
    data = _data(open_club, form_key="zwischenstand-1")
    first = services.submit_public(data, ip="1.2.3.4")
    second = services.submit_public(data, ip="1.2.3.4")
    assert first == second and MembershipRequest.objects.count() == 1 and len(mail.outbox) == 1
    # Gleichzeitig: Beide sehen noch keinen Antrag, die Datenbank lässt nur einen zu.
    monkeypatch.setattr(services, "_used", lambda key: None)
    monkeypatch.setattr(services, "is_address_limited", lambda email, now=None: False)
    with pytest.raises(IntegrityError):  # ohne Rückfall auf den vorhandenen Antrag: die Sperre der Datenbank
        services.submit_public(data, ip="1.2.3.4")
    monkeypatch.undo()
    real_used = services._used
    calls = {"count": 0}

    def late(key):
        calls["count"] += 1
        return None if calls["count"] == 1 else real_used(key)

    monkeypatch.setattr(services, "_used", late)
    monkeypatch.setattr(services, "is_address_limited", lambda email, now=None: False)
    assert services.submit_public(data, ip="1.2.3.4") == first
    assert MembershipRequest.objects.count() == 1 and len(mail.outbox) == 1


def test_double_click_in_form_creates_one_request(open_club):
    client = Client()
    _walk_public_until_summary(client, open_club)
    saved = dict(client.session["membership_apply"])
    url = reverse("membership_apply")
    assert "Bitte bestätige" in client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"}).text
    session = client.session
    session["membership_apply"] = saved  # zweiter POST mit demselben Zwischenstand
    session.save()
    again = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    assert "Bitte bestätige" in again.text
    assert MembershipRequest.objects.count() == 1 and len(mail.outbox) == 1


def test_double_submit_own(open_club, users, turnen):
    member = _adult(users["athletics_member"].person)
    data = _data(open_club, departments={turnen.pk: open_club["turnen"].pk}, form_key="zwischenstand-2")
    first = services.submit_own(member, data, by=users["athletics_member"])
    assert services.submit_own(member, data, by=users["athletics_member"]) == first
    assert MembershipRequest.objects.count() == 1


def test_minor_user_sees_no_apply_action(open_club, users, child):
    child_user = make_user("kim@example.org", person=child)
    client = Client()
    client.force_login(child_user)
    page = client.get(reverse("my_membership"))
    assert page.status_code == 200 and reverse("my_membership_apply") not in page.text
    parent = Client()
    parent.force_login(users["parent"])
    assert reverse("my_membership_apply") in parent.get(reverse("my_membership")).text


def test_deselected_department_drops_consent_versions(open_club, turnen):
    """Turnen wählen, Einwilligung beantworten, zurück, Turnen abwählen, absenden: keine falsche Meldung."""
    gym = _consent_template(turnen, "department_members", "Turnfotos")
    client = Client()
    url = reverse("membership_apply")
    _person_step(client)
    chosen = {"step": "memberships", "action": "next", "club_tariff": open_club["adult"].pk}
    client.post(url, {**chosen, f"department_{turnen.pk}": open_club["turnen"].pk})
    client.post(url, {"step": "consents", "action": "next", f"consent_{gym.pk}": "yes"})
    client.post(url, {"step": "mandate", "action": "back"})
    client.post(url, {"step": "consents", "action": "back"})
    client.post(url, {**chosen, f"department_{turnen.pk}": ""})
    client.post(url, {"step": "mandate", "action": "next", "account_holder": "Erika Neu", "iban": IBAN, "agreed": "on"})
    done = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    assert services.CONSENTS_CHANGED not in done.text and "Bitte bestätige" in done.text
    found = MembershipRequest.objects.get()
    assert found.consents == [] and [item.department for item in found.items.all()] == [None]
