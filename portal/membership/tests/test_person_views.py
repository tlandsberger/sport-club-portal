"""Tarif und SEPA-Mandat an der Personenseite (Vereinsleiter ändern, Administratoren sehen maskiert, Abteilungen
sehen ihren Tarif), „IBAN anzeigen“, Mandat von Papier, Abschnitt „Bankverbindung“ unter „Meine Daten“, „Neue
Bankverbindungen“ im Reiter „SEPA“, Mandatsschritt im Antrag unter „Ich“."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.accounts.tests.factories import make_user
from portal.core.models import AuditEntry
from portal.membership import mandates, services, tariffs
from portal.membership.mandates_validation import BANK_UNREADABLE
from portal.membership.models import Mandate, MandateKind, MembershipRequest, Tariff, TariffAssignment

from .test_apply import _data

pytestmark = pytest.mark.django_db

IBAN = "DE89370400440532013000"
FULL = "DE89 3704 0044 0532 0130 00"
MASK = "•••• 3000"


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


@pytest.fixture
def setup(open_club, users, turnen):
    trainer = users["trainer"].person
    tariffs.assign(trainer, None, open_club["adult"], by=None)
    tariffs.assign(trainer, turnen, open_club["turnen"], by=None)
    mandate = mandates.record_paper(trainer, "Theo Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    return {"trainer": trainer, "mandate": mandate, **open_club}


def _detail(client, person, area=None) -> str:
    url = reverse("people:detail", args=[person.pk]) + (f"?bereich={area}" if area else "")
    page = client.get(url)
    assert page.status_code == 200
    return page.text


def _section(text: str) -> str:
    """Nur der Abschnitt „Tarif und SEPA-Mandat“ (die Seite zeigt Vereinsleitern auch das Änderungsprotokoll)."""
    return text.split('id="tarif-mandat"', 1)[1].split("</section>", 1)[0]


def _no_full_iban(text: str) -> None:
    assert IBAN not in text and FULL not in text


# Personenseite


def test_person_page_for_head(setup, client_for):
    text = _detail(client_for("club_head"), setup["trainer"])
    assert 'id="h-tarif-mandat"' in text and "Erwachsene" in text and "Turnen" in text
    assert MASK in text and setup["mandate"].reference in text
    _no_full_iban(text)
    assert reverse("membership_mandate_reveal", args=[setup["mandate"].pk]) in text
    assert reverse("membership_person_tariff", args=[setup["trainer"].pk]) in text
    assert reverse("membership_mandate_paper", args=[setup["trainer"].pk]) in text


def test_person_page_for_admin_masked_read_only(setup, client_for):
    text = _detail(client_for("club_admin"), setup["trainer"])
    assert "Erwachsene" in text and MASK in text
    _no_full_iban(text)
    assert reverse("membership_mandate_reveal", args=[setup["mandate"].pk]) not in text
    assert reverse("membership_person_tariff", args=[setup["trainer"].pk]) not in text
    assert reverse("membership_mandate_paper", args=[setup["trainer"].pk]) not in text


def test_person_page_for_department_head_only_department_tariff(setup, users, client_for, turnen):
    text = _detail(client_for("turnen_head"), setup["trainer"])
    assert 'id="h-tarif-mandat"' in text and "Turnen" in text
    assert "Erwachsene" not in text and MASK not in text and setup["mandate"].reference not in text
    _no_full_iban(text)
    # Vereinsleiter, der auch Abteilungsleiter ist, im Bereich der Abteilung: nur deren Tarif, keine Bankdaten
    from portal.people.models import RoleKind
    from portal.people.services import assign_role

    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    text = _section(_detail(client_for("club_head"), setup["trainer"], area=str(turnen.pk)))
    assert "Turnen" in text and "Erwachsene" not in text
    assert MASK not in text


def test_person_page_unreadable_bank_data(setup, settings):
    settings.SECRET_KEY = "ein-anderer-schluessel"
    text = _detail(_login_head(), setup["trainer"])
    assert BANK_UNREADABLE in text


def _login_head():
    from portal.accounts.models import User

    client = Client()
    client.force_login(User.objects.get(email="club-head@example.org"))
    return client


def test_change_tariff_only_head(setup, client_for, turnen):
    trainer = setup["trainer"]
    url = reverse("membership_person_tariff", args=[trainer.pk])
    other = Tariff.objects.create(department=turnen, name="Turnen ermäßigt", amount=Decimal("3"))
    data = {"department": str(turnen.pk), "tariff": str(other.pk)}
    assert client_for("club_admin").post(url, data).status_code == 403
    assert client_for("turnen_head").post(url, data).status_code == 403
    assert client_for("athletics_member").post(url, data).status_code == 404
    response = client_for("club_head").post(url, data)
    assert response.status_code == 302 and response.url.startswith(reverse("people:detail", args=[trainer.pk]))
    assert TariffAssignment.objects.get(person=trainer, department=turnen).tariff == other
    assert AuditEntry.objects.filter(action="tariff_assign", person_id=trainer.pk).exists()
    # Tarif einer fremden Mitgliedschaft
    wrong = {"department": "", "tariff": str(other.pk)}
    assert client_for("club_head").post(url, wrong).status_code == 400


def test_change_tariff_needs_membership(setup, users, client_for, athletics):
    member = users["athletics_member"].person
    url = reverse("membership_person_tariff", args=[member.pk])
    assert client_for("club_head").post(url, {"department": "", "tariff": str(setup["adult"].pk)}).status_code == 302
    turnen_tariff = setup["turnen"]
    data = {"department": str(turnen_tariff.department_id), "tariff": str(turnen_tariff.pk)}
    assert client_for("club_head").post(url, data).status_code == 400


def test_reveal_page(setup, client_for):
    url = reverse("membership_mandate_reveal", args=[setup["mandate"].pk])
    assert client_for("club_head").get(url).status_code == 405
    assert client_for("club_admin").post(url).status_code == 403
    assert client_for("turnen_head").post(url).status_code == 404
    page = client_for("club_head").post(url)
    assert page.status_code == 200 and FULL in page.text and "no-store" in page["Cache-Control"]
    assert AuditEntry.objects.filter(action="mandate_reveal", person_id=setup["trainer"].pk).exists()


def test_reveal_page_unreadable(setup, client_for, settings):
    url = reverse("membership_mandate_reveal", args=[setup["mandate"].pk])
    settings.SECRET_KEY = "ein-anderer-schluessel"
    page = _login_head().post(url)
    assert page.status_code == 200 and BANK_UNREADABLE in page.text


def test_paper_mandate_page(setup, users, client_for):
    member = users["athletics_member"].person
    url = reverse("membership_mandate_paper", args=[member.pk])
    assert client_for("club_admin").get(url).status_code == 403
    assert client_for("turnen_head").get(url).status_code == 404
    assert client_for("club_head").get(url).status_code == 200
    bad = client_for("club_head").post(url, {"account_holder": "Lea", "iban": "DE00", "granted_on": "2020-01-01"})
    assert bad.status_code == 200 and not Mandate.objects.filter(person=member).exists()
    data = {"account_holder": "Lea Muster", "iban": FULL, "bic": "", "granted_on": "2020-01-01"}
    response = client_for("club_head").post(url, data)
    assert response.status_code == 302
    found = Mandate.objects.get(person=member)
    assert found.kind == MandateKind.PAPER and found.granted_on == date(2020, 1, 1)


# Meine Daten


def _my_data(client, person) -> str:
    page = client.get(reverse("people:my_data") + f"?person={person.pk}")
    assert page.status_code == 200
    return page.text


def test_my_data_bank_section(setup, users, client_for):
    text = _my_data(client_for("trainer"), setup["trainer"])
    assert 'id="h-bankverbindung"' in text and MASK in text and setup["mandate"].reference in text
    _no_full_iban(text)
    assert reverse("my_membership_bank", args=[setup["trainer"].pk]) in text


def test_my_data_minor_read_only_representative_changes(open_club, users, child, client_for):
    mandates.replace(child, "Pat Muster", IBAN, "", by=users["parent"])
    kim = make_user("kim@example.org", person=child)
    client = Client()
    client.force_login(kim)
    text = _my_data(client, child)
    assert MASK in text and reverse("my_membership_bank", args=[child.pk]) not in text
    assert "Person, die dich vertritt" in text
    assert client.get(reverse("my_membership_bank", args=[child.pk])).status_code == 403
    parent_text = _my_data(client_for("parent"), child)
    assert reverse("my_membership_bank", args=[child.pk]) in parent_text
    _no_full_iban(parent_text)


def test_bank_form_replaces_mandate(setup, client_for):
    trainer = setup["trainer"]
    url = reverse("my_membership_bank", args=[trainer.pk])
    client = client_for("trainer")
    page = client.get(url)
    assert page.status_code == 200 and "DE98ZZZ09999999999" in page.text
    _no_full_iban(page.text)  # das Formular ist leer
    data = {"account_holder": "Theo Muster", "iban": "DE02120300000000202051", "agreed": "on"}
    data["text_hash"] = services.mandate_text_hash()
    response = client.post(url, data)
    assert response.status_code == 302
    assert response.url == reverse("people:my_data") + f"?person={trainer.pk}#bankverbindung"
    active = mandates.active_of(trainer)
    assert active.kind == MandateKind.OWN and active.bank()[1] == "DE02120300000000202051"
    setup["mandate"].refresh_from_db()
    assert setup["mandate"].ended_on is not None
    # Fremde Person
    assert client_for("athletics_member").get(url).status_code == 404


def test_bank_form_stale_text(setup, client_for):
    url = reverse("my_membership_bank", args=[setup["trainer"].pk])
    data = {"account_holder": "Theo Muster", "iban": IBAN, "agreed": "on", "text_hash": "veraltet"}
    page = client_for("trainer").post(url, data)
    assert page.status_code == 200 and "geändert" in page.text
    assert mandates.active_of(setup["trainer"]) == setup["mandate"]


def test_my_membership_shows_tariff_and_masked_mandate(setup, client_for):
    text = client_for("trainer").get(reverse("my_membership")).text
    assert "Erwachsene" in text and "Turnen" in text and MASK in text
    _no_full_iban(text)


# Reiter „SEPA“


def test_sepa_tab_new_bank_and_acknowledge(setup, users, client_for):
    member = users["athletics_member"].person
    found = mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])
    page = client_for("club_head").get(reverse("membership_sepa"))
    assert 'id="neue-bankverbindungen"' in page.text and member.display_name in page.text and MASK in page.text
    _no_full_iban(page.text)
    url = reverse("membership_mandate_acknowledge", args=[found.pk])
    assert client_for("club_admin").post(url).status_code == 403
    assert client_for("turnen_head").post(url).status_code == 404
    assert client_for("club_head").post(url).status_code == 302
    found.refresh_from_db()
    assert found.acknowledged_at is not None


# Mandatsschritt im Antrag unter „Ich“ (Ruling T3-4)


def test_own_request_skips_mandate_step_with_active_mandate(setup, users, client_for, athletics):
    trainer = setup["trainer"]
    trainer.birth_date = date(1990, 1, 1)
    trainer.save()
    lauf = Tariff.objects.create(department=athletics, name="Lauf", amount=Decimal("3"), interval="monthly")
    client = client_for("trainer")
    url = reverse("my_membership_apply")
    client.post(url, {"step": "whom", "action": "next", "whom": trainer.pk})
    client.post(url, {"step": "memberships", "action": "next", f"department_{athletics.pk}": lauf.pk})
    summary = client.get(url).text
    assert "gilt weiter" in summary and MASK in summary and 'value="mandate"' not in summary
    _no_full_iban(summary)
    done = client.post(url, {"step": "summary", "action": "submit", "terms_accepted": "on"})
    assert done.status_code == 302
    found = MembershipRequest.objects.get()
    assert found.iban_encrypted == "" and found.mandate_agreed_at is None
    # Annehmen legt kein neues Mandat an, das bestehende läuft weiter
    services.decide(
        found,
        items={item.pk: (True, date.today(), item.tariff, "") for item in found.items.all()},
        by=users["club_head"],
        target=None,
        field_choices={},
        guardian_target=None,
    )
    assert list(Mandate.objects.filter(person=trainer)) == [setup["mandate"]]
    assert mandates.active_of(trainer) == setup["mandate"]


def test_prepare_requires_mandate_without_active_one(open_club, users, turnen):
    member = users["athletics_member"].person
    member.birth_date = date(1990, 1, 1)
    member.save()
    data = _data(open_club, departments={turnen.pk: open_club["turnen"].pk}, mandate={})
    with pytest.raises(ValidationError):
        services.submit_own(member, data, by=users["athletics_member"])
    # Öffentliches Formular: immer mit Mandat
    with pytest.raises(ValidationError):
        services.submit_public(_data(open_club, mandate={}), ip="1.2.3.4")


def test_reveal_page_paper_hint(setup, client_for):
    """Fix M2: Mandat von Papier ohne Portaltext, Hinweis auf das Original."""
    page = client_for("club_head").post(reverse("membership_mandate_reveal", args=[setup["mandate"].pk]))
    assert "Auf Papier erteilt – Text siehe Original." in page.text


def test_former_member_cannot_give_bank_details(setup, users, client_for):
    """Fix M1: Nach dem Ende der Vereinsmitgliedschaft kein „Bankverbindung ändern“ mehr."""
    from portal.people.models import ClubMembership

    trainer = setup["trainer"]
    ClubMembership.objects.filter(person=trainer).update(left_on=date(2021, 12, 31))
    client = client_for("trainer")
    url = reverse("my_membership_bank", args=[trainer.pk])
    assert client.get(url).status_code == 403
    assert url not in _my_data(client, trainer)
    assert url not in client.get(reverse("my_membership")).text


def test_request_page_mandate_texts(open_club, users, client_for, turnen):
    """Fix M3: „gilt weiter“ nur bei offenen Anträgen ohne Mandat im Antrag."""
    member = users["athletics_member"].person
    member.birth_date = date(1990, 1, 1)
    member.save()
    mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    found = services.submit_own(
        member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=users["athletics_member"]
    )
    url = reverse("membership_request", args=[found.pk])
    assert "gilt weiter" in client_for("club_head").get(url).text
    MembershipRequest.objects.filter(pk=found.pk).update(decided_at=timezone.now(), status="rejected")
    text = client_for("club_head").get(url).text
    assert "gilt weiter" not in text and "Kein SEPA-Mandat im Antrag." in text
