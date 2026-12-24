"""SEPA-Mandate (``mandates``): neue Bankverbindung unter „Meine Daten“, Mandat von Papier, Ende mit dem Austritt
und Wiederaufleben, volle IBAN nur für Vereinsleiter mit Protokoll, Maskierung, Zur Kenntnis nehmen, Geheimschlüssel
gewechselt."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from portal.core import crypto
from portal.core.models import AuditEntry
from portal.membership import mandates, resignation
from portal.membership.mandates_validation import BANK_UNREADABLE
from portal.membership.models import Mandate, MandateKind, MembershipSettings, NoticePeriod, NoticeRule
from portal.notifications.models import SentNotification
from portal.people.models import ClubMembership

pytestmark = pytest.mark.django_db

IBAN = "DE89370400440532013000"
OTHER_IBAN = "DE02120300000000202051"
ADULT = date(1990, 4, 1)


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


@pytest.fixture
def sepa(db):
    stored = MembershipSettings.load()
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.save()
    NoticeRule.objects.create(department=None, months=3, period=NoticePeriod.QUARTER)
    return stored


def _adult(person):
    person.birth_date = ADULT
    person.save()
    return person


def _no_bank_data(*texts: str) -> None:
    for text in texts:
        assert IBAN not in text and OTHER_IBAN not in text and "0532013000" not in text, text


def _all_audit_texts() -> list[str]:
    return [f"{entry.summary} {entry.changes}" for entry in AuditEntry.objects.all()]


def test_replace_creates_own_mandate_and_ends_old(sepa, users):
    member = _adult(users["athletics_member"].person)
    first = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 2, 1), by=users["club_head"])
    assert first.kind == MandateKind.PAPER and first.granted_on == date(2020, 2, 1) and first.acknowledged_at
    assert first.reference.startswith(f"M-{timezone.localdate().year}-")
    assert first.text == ""  # auf Papier erteilt: Text steht auf dem Original

    second = mandates.replace(member, "Lea Muster", "de02 1203 0000 0000 2020 51", "", by=users["athletics_member"])
    first.refresh_from_db()
    assert first.ended_on == timezone.localdate() and first.ended_reason == mandates.REPLACED_BY_OWN
    assert second.kind == MandateKind.OWN and second.bank() == ("Lea Muster", OTHER_IBAN)
    assert second.acknowledged_at is None and second.reference != first.reference
    assert mandates.active_of(member) == second
    assert AuditEntry.objects.filter(action="mandate_create", person_id=member.pk).count() == 2
    assert AuditEntry.objects.filter(action="mandate_end", person_id=member.pk).exists()
    # Hinweis an die Vereinsleitung, ohne Bankdaten
    sent = SentNotification.objects.get(user=users["club_head"])
    assert "Neue Bankverbindung" in sent.title
    _no_bank_data(sent.title, *[m.body for m in mail.outbox], *[m.subject for m in mail.outbox])
    _no_bank_data(*_all_audit_texts())


def test_replace_validates_and_checks_rights(sepa, users, child):
    member = _adult(users["athletics_member"].person)
    with pytest.raises(ValidationError):
        mandates.replace(member, "Lea Muster", "DE00370400440532013000", "", by=users["athletics_member"])
    with pytest.raises(ValidationError):
        mandates.replace(member, "", IBAN, "", by=users["athletics_member"])
    with pytest.raises(PermissionDenied):
        mandates.replace(member, "Lea Muster", IBAN, "", by=users["parent"])
    # Minderjährig: nur Vertreter
    from portal.accounts.tests.factories import make_user

    kim = make_user("kim@example.org", person=child)
    with pytest.raises(PermissionDenied):
        mandates.replace(child, "Kim Beispiel", IBAN, "", by=kim)
    assert mandates.replace(child, "Pat Muster", IBAN, "", by=users["parent"]).person == child
    # Vereinsleiter ändern Bankverbindungen nicht unter „Meine Daten“ fremder Personen
    with pytest.raises(PermissionDenied):
        mandates.replace(member, "Lea Muster", IBAN, "", by=users["club_head"])
    assert not Mandate.objects.filter(person=member).exists()


def test_replace_without_creditor_id(users):
    member = _adult(users["athletics_member"].person)
    with pytest.raises(ValidationError):
        mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])


def test_record_paper_only_head(sepa, users):
    member = users["athletics_member"].person
    for name in ("club_admin", "turnen_head", "athletics_member"):
        with pytest.raises(PermissionDenied):
            mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users[name])
    with pytest.raises(ValidationError):
        mandates.record_paper(
            member, "Lea Muster", IBAN, "", timezone.localdate() + timedelta(days=1), by=users["club_head"]
        )


def test_reveal_only_head_and_logged(sepa, users):
    member = users["athletics_member"].person
    found = mandates.record_paper(member, "Lea Muster", IBAN, "COBADEFFXXX", date(2020, 1, 1), by=users["club_head"])
    assert mandates.masked(found) == "•••• 3000"
    for name in ("club_admin", "turnen_head", "athletics_member"):
        with pytest.raises(PermissionDenied):
            mandates.reveal(found, by=users[name])
    assert not AuditEntry.objects.filter(action="mandate_reveal").exists()
    assert mandates.reveal(found, by=users["club_head"]) == IBAN
    entry = AuditEntry.objects.get(action="mandate_reveal")
    assert entry.person_id == member.pk and found.reference in entry.summary
    _no_bank_data(*_all_audit_texts())


def test_changed_secret_key_is_handled(sepa, users, settings):
    member = users["athletics_member"].person
    found = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    settings.SECRET_KEY = "ein-anderer-schluessel"
    assert mandates.masked(found) == BANK_UNREADABLE
    assert mandates.holder(found) == BANK_UNREADABLE
    with pytest.raises(crypto.DecryptError):
        mandates.reveal(found, by=users["club_head"])
    assert not AuditEntry.objects.filter(action="mandate_reveal").exists()


def test_resignation_ends_mandate_and_withdraw_revives(sepa, users):
    member = _adult(users["athletics_member"].person)
    found = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    left = resignation.declare(member, None, by=users["athletics_member"])
    found.refresh_from_db()
    assert found.ended_on == left.left_on and found.ended_reason == mandates.RESIGNATION_REASON
    assert found.ended_resignation == left
    # bis zum Austrittsdatum läuft es weiter
    assert mandates.active_of(member) == found
    assert mandates.active_of(member, on=left.left_on + timedelta(days=1)) is None

    later = left.left_on + timedelta(days=31)
    resignation.change_date(left, later, by=users["club_head"])
    found.refresh_from_db()
    assert found.ended_on == later

    resignation.withdraw(left, by=users["club_head"])
    found.refresh_from_db()
    assert found.ended_on is None and found.ended_reason == "" and found.ended_resignation is None
    assert AuditEntry.objects.filter(action="mandate_revive", person_id=member.pk).exists()


def test_department_resignation_keeps_mandate(sepa, users, athletics):
    member = _adult(users["athletics_member"].person)
    found = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    resignation.declare(member, athletics, by=users["athletics_member"])
    found.refresh_from_db()
    assert found.ended_on is None


def test_new_bank_during_notice_period_ends_with_club(sepa, users):
    """Neue Bankverbindung nach erklärtem Austritt: Das neue Mandat endet mit dem Verein, das alte bleibt beendet,
    auch wenn der Austritt zurückgenommen wird; das neue lebt dann wieder auf."""
    member = _adult(users["athletics_member"].person)
    old = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    left = resignation.declare(member, None, by=users["athletics_member"])
    new = mandates.replace(member, "Lea Muster", OTHER_IBAN, "", by=users["athletics_member"])
    old.refresh_from_db()
    assert old.ended_on == timezone.localdate() and old.ended_resignation is None
    assert new.ended_on == ClubMembership.objects.get(person=member).left_on and new.ended_resignation == left
    resignation.withdraw(left, by=users["club_head"])
    old.refresh_from_db()
    new.refresh_from_db()
    assert old.ended_on is not None and new.ended_on is None


def test_acknowledge_new_bank(sepa, users):
    member = _adult(users["athletics_member"].person)
    found = mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])
    assert list(mandates.unacknowledged()) == [found]
    with pytest.raises(PermissionDenied):
        mandates.acknowledge(found, by=users["club_admin"])
    mandates.acknowledge(found, by=users["club_head"])
    assert not mandates.unacknowledged().exists()
    assert AuditEntry.objects.filter(action="mandate_acknowledge", person_id=member.pk).exists()


def test_paper_mandate_with_older_date_wins_same_day(sepa, users):
    """Fix I1: Ein Mandat von Papier mit früherem Erteilungsdatum ersetzt ein jüngeres – auch am Tag der Erfassung."""
    from portal.membership import export

    member = _adult(users["athletics_member"].person)
    own = mandates.replace(member, "Lea Muster", OTHER_IBAN, "", by=users["athletics_member"])
    paper = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2019, 5, 1), by=users["club_head"])
    own.refresh_from_db()
    assert own.ended_on == timezone.localdate()
    assert mandates.active_of(member) == paper
    assert mandates.active_for([member.pk])[member.pk] == paper
    rows = export.rows(timezone.localdate(), only_mandate=True)
    assert {row[13] for row in rows[1:]} == {paper.reference}


def test_retroactive_resignation_keeps_replaced_mandate(sepa, users):
    """Fix I2: Ein rückwirkender Austritt beendet kein schon ersetztes Mandat, ``ended_on`` nie vor der Erteilung;
    Zurücknehmen belebt nur das durch ihn beendete."""
    NoticeRule.objects.filter(department__isnull=True).update(months=0, period=NoticePeriod.MONTH)
    member = _adult(users["athletics_member"].person)
    old = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    new = mandates.replace(member, "Lea Muster", OTHER_IBAN, "", by=users["athletics_member"])
    received = timezone.localdate().replace(day=1) - timedelta(days=40)
    left = resignation.declare(member, None, by=users["club_head"], received=received)
    assert left.left_on < timezone.localdate()
    old.refresh_from_db()
    new.refresh_from_db()
    assert old.ended_reason == mandates.REPLACED_BY_OWN and old.ended_resignation is None
    assert old.ended_on == timezone.localdate()
    assert new.ended_resignation == left and new.ended_on == new.granted_on  # nicht vor der Erteilung
    # Zurücknehmen geht nach dem Austrittsdatum nicht mehr (``resignation.withdraw``); der Hook belebt aber auch sonst
    # nur, was dieser Austritt beendet hat.
    mandates.revive_for_resignation(left, by=users["club_head"])
    old.refresh_from_db()
    new.refresh_from_db()
    assert old.ended_on == timezone.localdate() and old.ended_reason == mandates.REPLACED_BY_OWN
    assert new.ended_on is None
    assert mandates.active_of(member) == new


def test_replace_only_for_club_members(sepa, users):
    """Fix M1: Ehemalige Mitglieder geben keine Bankverbindung mehr an."""
    member = _adult(users["athletics_member"].person)
    ClubMembership.objects.filter(person=member).update(left_on=date(2021, 12, 31))
    with pytest.raises(ValidationError) as problem:
        mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])
    assert mandates.NOT_A_MEMBER in problem.value.messages


def test_daily_job_ends_mandates_of_left_members(sepa, users):
    """Ruling T5-6: Endet die Vereinsmitgliedschaft ohne erklärten Austritt, endet das Mandat mit ihr (nie vor der
    Erteilung); Mandate mit Austritt und laufende Mitgliedschaften bleiben unberührt."""
    member = _adult(users["athletics_member"].person)
    found = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    trainer = users["trainer"].person
    other = mandates.record_paper(trainer, "Theo Muster", IBAN, "", date(2023, 1, 1), by=users["club_head"])
    # Künftiger Austritt: noch korrigierbar, der Job ändert nichts
    ClubMembership.objects.filter(person=member).update(left_on=timezone.localdate() + timedelta(days=60))
    assert mandates.end_for_left_members() == 0
    found.refresh_from_db()
    assert found.ended_on is None
    # Austritt wirksam (Datum vor heute): beendet zum Austrittsdatum
    late = timezone.localdate() - timedelta(days=1)
    ClubMembership.objects.filter(person=member).update(left_on=late)
    assert mandates.end_for_left_members() == 1
    found.refresh_from_db()
    other.refresh_from_db()
    assert found.ended_on == late and found.ended_reason == mandates.MEMBERSHIP_ENDED
    assert other.ended_on is None
    assert AuditEntry.objects.filter(action="mandate_end", person_id=member.pk, actor_id=None).exists()
    assert mandates.end_for_left_members() == 0  # kein zweites Mal
    # Austrittsdatum vor der Erteilung: endet am Tag der Erteilung
    ClubMembership.objects.filter(person=trainer).update(left_on=date(2022, 6, 30))
    mandates.end_for_left_members()
    other.refresh_from_db()
    assert other.ended_on == date(2023, 1, 1)
    from portal.core import scheduler

    assert mandates.end_for_left_members_job in scheduler._daily


def test_record_paper_only_for_club_members(sepa, users, client_for):
    """Fix-Runde 2: Mandate von Papier nur für laufende Vereinsmitgliedschaften; das Formular zeigt die Meldung."""
    from django.urls import reverse

    member = users["athletics_member"].person
    ClubMembership.objects.filter(person=member).update(left_on=date(2021, 12, 31))
    with pytest.raises(ValidationError) as problem:
        mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    assert mandates.NOT_A_MEMBER in problem.value.messages
    data = {"account_holder": "Lea Muster", "iban": IBAN, "bic": "", "granted_on": "2020-01-01"}
    page = client_for("club_head").post(reverse("membership_mandate_paper", args=[member.pk]), data)
    assert page.status_code == 200 and mandates.NOT_A_MEMBER in page.text
    assert not Mandate.objects.filter(person=member).exists()


def test_future_member_may_give_mandate(sepa, users):
    """Fix-Runde 3: Eintritt in der Zukunft (z. B. zum Monatsersten) zählt schon als Vereinsmitglied."""
    member = _adult(users["athletics_member"].person)
    ClubMembership.objects.filter(person=member).update(joined_on=timezone.localdate() + timedelta(days=10))
    assert mandates.is_member(member)
    own = mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])
    paper = mandates.record_paper(member, "Lea Muster", OTHER_IBAN, "", date(2020, 1, 1), by=users["club_head"])
    assert own.kind == MandateKind.OWN and paper.kind == MandateKind.PAPER
