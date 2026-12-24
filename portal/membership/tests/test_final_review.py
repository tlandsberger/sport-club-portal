"""Funde der Gesamtprüfung: alter Austritt nach Wiedereintritt, Einladung beim Zusammenführen, Begrenzung je
Zieladresse und IPv6-Netz, Mail-Versand als Voraussetzung, Menü „Mitgliedschaft“, Antrag ohne Antragsteller."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.core import mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import Invitation
from portal.club.models import Club, MailSettings
from portal.membership import config, resignation, rights, services
from portal.membership.models import MembershipRequest, NoticePeriod, NoticeRule, RequestStatus
from portal.people.models import ClubMembership, Person, Representation

from .test_apply import ADULT, _adult, _data
from .test_decide import CHILD_BORN, _decide, _minor, _public

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


# I1: nur der aktuelle Austritt lässt sich ändern oder zurücknehmen


def test_old_resignation_not_changeable_after_rejoin(open_club, users, client_for):
    member = _adult(users["athletics_member"].person)
    NoticeRule.objects.filter(department=None).update(months=0, period=NoticePeriod.MONTH)
    old = resignation.declare(member, None, by=users["athletics_member"])
    # Inzwischen ausgetreten und wieder eingetreten (neue, offene Mitgliedschaft).
    ClubMembership.objects.filter(person=member).update(joined_on=timezone.localdate(), left_on=None)
    assert not resignation.is_current(old)
    with pytest.raises(resignation.MembershipError, match="gilt nicht mehr"):
        resignation.change_date(old, old.left_on + timedelta(days=31), by=users["club_head"])
    with pytest.raises(resignation.MembershipError, match="gilt nicht mehr"):
        resignation.withdraw(old, by=users["club_head"])
    assert ClubMembership.objects.get(person=member).left_on is None
    page = client_for("club_head").get(reverse("membership_resignations"))
    assert reverse("membership_resignation_date", args=[old.pk]) not in page.text
    assert reverse("membership_resignation_withdraw", args=[old.pk]) not in page.text
    # Ein neuer Austritt ist der aktuelle.
    new = resignation.declare(member, None, by=users["athletics_member"])
    assert resignation.is_current(new) and not resignation.is_current(old)


# I2: beim Zusammenführen nur an eine schon gespeicherte Adresse einladen


def test_merge_does_not_fill_email_without_choice(open_club, users):
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT)
    found = _public(open_club)
    rows = {row.name: row for row in services.compare(found, existing)}
    assert rows["email"].choice and rows["city"].choice is False
    decided = _decide(found, users["club_head"], target=existing)
    existing.refresh_from_db()
    assert existing.email == "" and existing.city == "Musterstadt"
    assert not Invitation.objects.exists()
    assert any("Einladung" in note for note in decided.notes)


def test_merge_with_taken_email_does_not_invite(open_club, users):
    """Die Adresse aus dem Antrag lädt nie eine vorhandene Person ein, auch wenn sie übernommen wird."""
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT, email="alt@example.org")
    found = _public(open_club)
    decided = _decide(found, users["club_head"], target=existing, field_choices={"email": "take"})
    existing.refresh_from_db()
    assert existing.email == "erika@example.org"
    assert not Invitation.objects.exists() and any("Einladung" in note for note in decided.notes)


def test_merge_with_same_stored_email_invites(open_club, users):
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT, email="ERIKA@example.org")
    _decide(_public(open_club), users["club_head"], target=existing)
    assert list(Invitation.objects.values_list("person_id", flat=True)) == [existing.pk]


def test_guardian_target_with_other_address_not_invited(open_club, users):
    guardian = Person.objects.create(first_name="Gerda", last_name="Neu", email="gerda-alt@example.org")
    found = _minor(open_club)
    assert guardian in services.guardian_duplicates(found)
    decided = _decide(found, users["club_head"], guardian_target=guardian)
    assert Representation.objects.filter(representative=guardian, represented=decided.person).exists()
    assert not Invitation.objects.exists() and any("Einladung" in note for note in decided.notes)
    guardian.refresh_from_db()
    assert guardian.email == "gerda-alt@example.org"


def test_guardian_target_with_same_address_invited(open_club, users):
    guardian = Person.objects.create(first_name="Gerda", last_name="Neu", email="gerda@example.org")
    _decide(_minor(open_club), users["club_head"], guardian_target=guardian)
    assert list(Invitation.objects.values_list("person_id", "email")) == [(guardian.pk, "gerda@example.org")]


# I3 (mit M4): Begrenzung


def test_ipv6_counts_per_64_network(open_club):
    assert services.ip_hash("2001:db8:1:2::1") == services.ip_hash("2001:db8:1:2:ffff::9")
    assert services.ip_hash("2001:db8:1:2::1") != services.ip_hash("2001:db8:1:3::1")
    assert services.ip_hash("1.2.3.4") != services.ip_hash("1.2.3.5")
    for number in range(services.REQUEST_LIMIT):
        data = _data(open_club, applicant=_data(open_club)["applicant"] | {"email": f"p{number}@example.org"})
        services.submit_public(data, ip=f"2001:db8:1:2::{number + 1}")
    with pytest.raises(services.RequestLimitError):
        services.submit_public(_data(open_club), ip="2001:db8:1:2::abcd")


def test_three_unconfirmed_requests_per_address_in_24_hours(open_club):
    """Höchstens 3 unbestätigte Anträge an dieselbe Adresse in 24 Stunden; weitere ohne Mail, gleiche Antwort."""
    for number in range(services.ADDRESS_LIMIT):
        found = services.submit_public(_data(open_club), ip=f"1.1.1.{number + 1}")
        assert found.pk is not None
    assert MembershipRequest.objects.count() == 3 and len(mail.outbox) == 3
    fourth = services.submit_public(_data(open_club), ip="2.2.2.2")
    assert fourth.pk is None  # nach außen gleich, gespeichert wird nichts
    assert MembershipRequest.objects.count() == 3 and len(mail.outbox) == 3
    # Andere Schreibweise derselben Adresse zählt mit.
    upper = _data(open_club, applicant=_data(open_club)["applicant"] | {"email": "ERIKA@example.org"})
    assert services.submit_public(upper, ip="3.3.3.3").pk is None
    # Nach 24 Stunden geht es wieder.
    MembershipRequest.objects.update(created_at=timezone.now() - timedelta(hours=24, minutes=1))
    assert services.submit_public(_data(open_club), ip="4.4.4.4").pk is not None
    assert len(mail.outbox) == 4


def test_confirmed_requests_do_not_count_for_address(open_club):
    for number in range(services.ADDRESS_LIMIT):
        found = services.submit_public(_data(open_club), ip=f"1.1.1.{number + 1}")
        services.confirm(found.confirm_token)
    assert services.submit_public(_data(open_club), ip="5.5.5.5").pk is not None


def test_address_limit_applies_to_guardian_address(open_club):
    child = {**_data(open_club)["applicant"], "first_name": "Ida", "birth_date": CHILD_BORN, "email": ""}
    guardian = {"first_name": "Gerda", "last_name": "Neu", "email": "gerda@example.org", "phone": ""}
    data = _data(open_club, applicant=child, guardian=guardian, club_tariff=open_club["youth"].pk)
    for number in range(services.ADDRESS_LIMIT):
        assert services.submit_public(data, ip=f"6.6.6.{number + 1}").pk is not None
    assert services.submit_public(data, ip="7.7.7.7").pk is None


# I4: Mail-Versand als Voraussetzung


def test_mail_setup_is_prerequisite(open_club, settings):
    settings.TEST_MAIL_DIR = ""
    assert services.accepting()
    MailSettings.objects.update(host="")
    assert config.MISSING_MAIL in config.missing_prerequisites()
    assert not services.accepting()
    cfg = MailSettings.load()
    cfg.host = "smtp.example.org"
    cfg.set_password("geheim")
    cfg.save()
    assert services.accepting()
    settings.SECRET_KEY = "ein-anderer-schluessel"
    assert config.MISSING_MAIL_UNREADABLE in config.missing_prerequisites()
    assert not services.accepting()


# M1: Menü „Mitgliedschaft“ nur, wenn wirklich Anträge angenommen werden


def test_membership_page_needs_real_accepting(open_club, users):
    head = users["club_head"]
    assert rights.has_membership_page(head)
    club = Club.load()
    club.privacy_url = ""
    club.save()
    assert not services.accepting()
    assert not rights.has_membership_page(head)


# M3: Antrag unter „Ich“, dessen Antragsteller es nicht mehr gibt


def test_request_without_submitter_creates_no_guardian(open_club, users, child):
    parent = users["parent"]
    ClubMembership.objects.filter(person=child).update(left_on=date(2021, 1, 1))  # nur so ist „Verein“ beantragbar
    found = services.submit_own(child, _data(open_club, club_tariff=open_club["youth"].pk), by=parent)
    MembershipRequest.objects.filter(pk=found.pk).update(submitted_by=None)
    found.refresh_from_db()
    Representation.objects.filter(represented=child).delete()  # Vertreter gelöscht
    count = Person.objects.count()
    child.email = "kind@example.org"
    child.save()
    decided = _decide(found, users["club_head"])
    assert Person.objects.count() == count
    assert not Invitation.objects.exists()
    assert any("gestellt hat" in note for note in decided.notes)
    assert decided.status == RequestStatus.ACCEPTED
