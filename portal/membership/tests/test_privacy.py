"""Auskunft „Mitgliedschaft“ (``services.export_person``): Anträge, Austritte, Tarife und SEPA-Mandate; die volle IBAN
nur zur eigenen Person und nur für berechtigte Abrufende; keine Bankdaten fremder Anträge."""

from __future__ import annotations

import json
from datetime import date

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from portal.membership import mandates, rights, services, tariffs
from portal.membership.mandates_validation import BANK_UNREADABLE
from portal.membership.models import Mandate, MembershipRequest, Resignation

from .test_apply import IBAN, _consent_template, _data
from .test_decide import _decide, _minor, _public

pytestmark = pytest.mark.django_db

OTHER_IBAN = "DE02120300000000202051"


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


def _accepted(open_club, head, **over):
    found = _public(open_club, **over)
    _decide(found, head)
    found.refresh_from_db()
    return found


def test_export_contains_requests_resignations_tariffs_mandates(open_club, users):
    photos = _consent_template(None, "club_members", "Fotos")
    found = _accepted(open_club, users["club_head"], consents={photos.pk: True})
    person = found.person
    mandate = Mandate.objects.get(person=person)
    Resignation.objects.create(person=person, received_on=date(2026, 1, 5), left_on=date(2026, 3, 31))

    data = services.export_person(person, full_iban=True)

    json.dumps(data)
    assert list(data) == ["Mitgliedsanträge", "Austritte", "Tarife", "SEPA-Mandate"]
    [request] = data["Mitgliedsanträge"]
    assert request["Stand"] == "angenommen"
    assert request["Kontaktadresse"] == "erika@example.org"
    assert request["Angaben zur Person"]["Vorname"] == "Erika"
    assert request["Beantragte Mitgliedschaften"] == [
        {
            "Mitgliedschaft": "Verein",
            "Tarif": "Erwachsene",
            "Entscheidung": "angenommen",
            "Eintritt": timezone.localdate().isoformat(),
            "Begründung": "",
        }
    ]
    assert request["Einwilligungen"] == [{"Vorlage": "Fotos", "Eingewilligt": True}]
    assert request["SEPA-Mandat"]["IBAN"] == IBAN and request["SEPA-Mandat"]["Kontoinhaber"] == "Erika Neu"
    [row] = data["Austritte"]
    assert row["Mitgliedschaft"] == "Verein" and row["Austritt zum"] == "2026-03-31"
    assert row["Eingang"] == "2026-01-05" and row["Zurückgenommen"] is None
    assert data["Tarife"] == [
        {
            "Mitgliedschaft": "Verein",
            "Tarif": "Erwachsene",
            "Betrag": "60.00",
            "Zahlungsrhythmus": "jährlich",
            "Seit": timezone.localdate().isoformat(),
        }
    ]
    [exported] = data["SEPA-Mandate"]
    assert exported["Mandatsreferenz"] == mandate.reference
    assert exported["IBAN"] == IBAN and exported["Kontoinhaber"] == "Erika Neu"
    assert exported["Art"] == "Mitgliedsantrag" and exported["Beendet am"] is None
    assert exported["Mandatstext"] == mandate.text
    # Unerkannt bleiben Schlüssel und technische Kennungen
    text = json.dumps(data, ensure_ascii=False)
    for secret in (found.confirm_token, found.form_key, found.ip_hash, mandate.iban_encrypted):
        assert not secret or secret not in text


def test_export_masks_iban_without_right(open_club, users):
    person = _accepted(open_club, users["club_head"]).person

    data = services.export_person(person, full_iban=False)

    text = json.dumps(data, ensure_ascii=False)
    assert IBAN not in text and "0532013000" not in text
    assert data["SEPA-Mandate"][0]["IBAN"] == "•••• 3000"
    assert data["Mitgliedsanträge"][0]["SEPA-Mandat"]["IBAN"] == "•••• 3000"


def test_full_iban_right(users, child):
    head, admin, parent = users["club_head"], users["club_admin"], users["parent"]
    member = users["athletics_member"]
    assert rights.can_see_full_iban(member, member.person)
    assert rights.can_see_full_iban(parent, child)
    assert rights.can_see_full_iban(head, child)
    assert not rights.can_see_full_iban(admin, child)  # Vereinsadministratoren nur maskiert
    assert not rights.can_see_full_iban(member, child)
    assert not rights.can_see_full_iban(None, child)


def test_export_unreadable_bank_data(open_club, users, settings):
    person = _accepted(open_club, users["club_head"]).person
    settings.SECRET_KEY = "ein-ganz-anderer-geheimschluessel-fuer-den-test"

    data = services.export_person(person, full_iban=True)

    assert data["SEPA-Mandate"][0]["IBAN"] == BANK_UNREADABLE
    assert data["SEPA-Mandate"][0]["Kontoinhaber"] == BANK_UNREADABLE
    assert data["Mitgliedsanträge"][0]["SEPA-Mandat"]["IBAN"] == BANK_UNREADABLE


def test_export_matched_by_email_without_foreign_bank_data(open_club, users):
    """Der Antrag für ein (noch nicht angenommenes) Kind betrifft die erziehungsberechtigte Person: Er steht in
    ihrer Auskunft mit ihren Angaben, aber ohne Angaben und Bankdaten des Kinds."""
    parent = users["parent"].person
    parent.email = "gerda@example.org"
    parent.save()
    found = _minor(open_club, guardian_email="Gerda@example.org")

    data = services.export_person(parent, full_iban=True)

    [request] = data["Mitgliedsanträge"]
    assert request["Beantragt für"] == "Ben Neu"
    assert request["Erziehungsberechtigte Person"]["E-Mail"] == "Gerda@example.org"
    assert request["Angaben zur Person"] is None
    assert request["SEPA-Mandat"] is None and request["SEPA-Mandat im Antrag"] is True
    text = json.dumps(data, ensure_ascii=False)
    assert IBAN not in text and "Hauptstraße" not in text
    # Wer nichts damit zu tun hat, sieht den Antrag nicht
    assert services.export_person(users["athletics_member"].person, full_iban=True)["Mitgliedsanträge"] == []
    assert found.person is None


def test_export_matched_by_user_email_for_own_public_request(open_club, users):
    member = users["athletics_member"]
    found = _public(open_club, applicant={**_data(open_club)["applicant"], "email": member.email})

    [request] = services.export_person(member.person, full_iban=True)["Mitgliedsanträge"]

    assert request["Angaben zur Person"]["E-Mail"] == member.email
    assert request["SEPA-Mandat"] is None  # nur in der Auskunft der Person, zu der der Antrag gehört
    assert found.person is None


def test_export_after_reduction(open_club, users):
    from portal.membership import retention

    person = _accepted(open_club, users["club_head"]).person
    retention.cleanup()

    [request] = services.export_person(person, full_iban=True)["Mitgliedsanträge"]

    assert request["Stand"] == "angenommen" and request["Angaben zur Person"] is None
    assert request["SEPA-Mandat"] is None and request["Reduziert auf die Entscheidung am"]
    assert request["Beantragte Mitgliedschaften"][0]["Entscheidung"] == "angenommen"


def test_export_query_count(open_club, users, turnen):
    head = users["club_head"]
    small = _accepted(open_club, head, form_key="a").person
    large = _accepted(
        open_club,
        head,
        form_key="b",
        applicant={**_data(open_club)["applicant"], "first_name": "Jana", "email": "jana@example.org"},
        departments={turnen.pk: open_club["turnen"].pk},
    ).person
    mandates.record_paper(large, "Jana Neu", OTHER_IBAN, "", timezone.localdate(), by=head)
    tariffs.assign(large, turnen, open_club["turnen"], by=head)
    for number in range(3):
        Resignation.objects.create(person=large, received_on=date(2026, 1, number + 1), left_on=date(2026, 3, 31))
        MembershipRequest.objects.create(person=large, email=f"jana{number}@example.org", status="rejected")

    with CaptureQueriesContext(connection) as few:
        services.export_person(small, full_iban=True)
    with CaptureQueriesContext(connection) as many:
        data = services.export_person(large, full_iban=True)

    assert len(many) == len(few)
    assert len(data["SEPA-Mandate"]) == 2 and len(data["Mitgliedsanträge"]) == 4


# Fix-Runde 1


def test_minor_with_own_user_sees_masked_iban_only(users, child):
    """Minderjährige handeln nicht selbst (``acts_for``): Auch in der eigenen Auskunft nur die maskierte IBAN."""
    from portal.accounts.tests.factories import make_user

    child_user = make_user("kim@example.org", person=child)
    assert child.birth_date is not None and rights.is_minor(child)
    assert not rights.can_see_full_iban(child_user, child)
    assert rights.can_see_full_iban(users["parent"], child)


def test_export_contains_acknowledgements_and_ended_departments(open_club, users, turnen):
    found = _accepted(open_club, users["club_head"], departments={turnen.pk: open_club["turnen"].pk})
    person = found.person
    period = person.department_memberships.get()
    now = timezone.now()
    Resignation.objects.create(
        person=person,
        received_on=date(2026, 1, 5),
        left_on=date(2026, 3, 31),
        acknowledged_at=now,
        ended_departments=[{"id": period.pk, "left_on": None}, {"id": 999999, "left_on": None}],
    )
    Mandate.objects.filter(person=person).update(acknowledged_at=now)

    data = services.export_person(person, full_iban=True)

    [row] = data["Austritte"]
    assert row["Zur Kenntnis genommen"] == timezone.localtime(now).isoformat()
    assert row["Beendete Abteilungen"] == "Turnen"
    assert data["SEPA-Mandate"][0]["Zur Kenntnis genommen"] == timezone.localtime(now).isoformat()


def test_export_query_count_with_ended_departments(open_club, users, turnen, athletics):
    head = users["club_head"]
    small = _accepted(open_club, head, form_key="a").person
    large = _accepted(
        open_club, head, form_key="b", applicant={**_data(open_club)["applicant"], "first_name": "Jana"}
    ).person
    for person in (small, large):
        Resignation.objects.create(person=person, received_on=date(2026, 1, 5), left_on=date(2026, 3, 31))
    from portal.people.models import DepartmentMembership

    periods = [
        DepartmentMembership.objects.create(person=large, department=dep, joined_on=date(2020, 1, 1))
        for dep in (turnen, athletics)
    ]
    Resignation.objects.filter(person=large).update(ended_departments=[{"id": p.pk, "left_on": None} for p in periods])

    with CaptureQueriesContext(connection) as few:
        services.export_person(small, full_iban=True)
    with CaptureQueriesContext(connection) as many:
        data = services.export_person(large, full_iban=True)

    assert len(many) == len(few)
    assert data["Austritte"][0]["Beendete Abteilungen"] == "Turnen, Leichtathletik"


def test_request_logs_without_person_name_no_names(open_club, users):
    """Ruling T6-6: Protokolltexte zu Anträgen ohne Person nennen nur die Antragsnummer, keine Namen oder Adressen."""
    from portal.core.models import AuditEntry

    found = _public(open_club)
    _decide(found, users["club_head"], items={i.pk: (False, None, i.tariff, "Keine Plätze") for i in found.items.all()})
    child = _minor(open_club, form_key="x")

    entries = list(AuditEntry.objects.filter(action__in=["request_create", "request_confirm", "request_decide"]))
    assert {entry.action for entry in entries} == {"request_create", "request_confirm", "request_decide"}
    for entry in entries:
        assert entry.person_id is None
        text = f"{entry.summary} {entry.changes}"
        for secret in ("Erika", "Neu", "Ben", "erika@example.org", "gerda@example.org"):
            assert secret not in text, text
    assert f"Mitgliedsantrag Nr. {found.pk}" in AuditEntry.objects.get(action="request_decide").summary
    assert AuditEntry.objects.filter(summary__contains=f"Nr. {child.pk}").exists()


def test_request_submit_for_new_child_without_name(open_club, users):
    from portal.core.models import AuditEntry

    parent = users["parent"].person
    parent.birth_date = date(1985, 1, 1)
    parent.save()
    data = _data(
        open_club,
        applicant={**_data(open_club)["applicant"], "first_name": "Ben", "birth_date": date(2016, 3, 1), "email": ""},
        club_tariff=open_club["youth"].pk,
    )
    found = services.submit_own(None, data, by=users["parent"])

    entry = AuditEntry.objects.get(action="request_submit")
    assert entry.person_id is None and "Ben" not in entry.summary
    assert entry.summary.startswith(f"Mitgliedsantrag Nr. {found.pk} gestellt")
