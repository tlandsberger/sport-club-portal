"""„Tarif prüfen“: Tarife, deren Altersgrenze nicht mehr passt (nach „Alter für Tarife“), und „neue
Bankverbindungen“ in „Zu tun“ der Vereinsleiter, mit fester Zahl Abfragen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.core import todo
from portal.membership import mandates, tariffs
from portal.membership.models import AgeMode, MembershipSettings, Tariff
from portal.people.models import ClubMembership, DepartmentMembership

pytestmark = pytest.mark.django_db

IBAN = "DE89370400440532013000"


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


def _mode(mode: str) -> None:
    stored = MembershipSettings.load()
    stored.age_mode = mode
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.save()


@pytest.fixture
def youth(db):
    return Tariff.objects.create(name="Jugend", amount=Decimal("30"), max_age=17)


def _texts(users, name="club_head") -> list[str]:
    return [item.text for item in todo.collect(User.objects.get(pk=users[name].pk))]


def test_review_by_year_and_birthdate(users, youth, turnen):
    year = timezone.localdate().year
    member = users["athletics_member"].person
    # wird in diesem Jahr 18, aber erst am 31.12.
    member.birth_date = date(year - 18, 12, 31)
    member.save()
    tariffs.assign(member, None, youth, by=None)
    _mode(AgeMode.YEAR)
    assert [item.person for item in tariffs.review()] == [member]
    _mode(AgeMode.BIRTHDATE)
    assert tariffs.review(on=date(year, 6, 1)) == []
    # an seinem Geburtstag
    assert [item.person for item in tariffs.review(on=date(year, 12, 31))] == [member]


def test_review_skips_unknown_birthdate_and_ended_memberships(users, youth, turnen):
    _mode(AgeMode.BIRTHDATE)
    member = users["athletics_member"].person
    tariffs.assign(member, None, youth, by=None)
    assert tariffs.review() == []  # ohne Geburtsdatum keine Aussage
    member.birth_date = date(1990, 1, 1)
    member.save()
    assert len(tariffs.review()) == 1
    ClubMembership.objects.filter(person=member).update(left_on=date(2021, 1, 1))
    assert tariffs.review() == []
    # Abteilungstarif einer laufenden bzw. beendeten Abteilungsmitgliedschaft
    trainer = users["trainer"].person
    trainer.birth_date = date(1990, 1, 1)
    trainer.save()
    kids = Tariff.objects.create(department=turnen, name="Kinderturnen", amount=Decimal("3"), max_age=12)
    tariffs.assign(trainer, turnen, kids, by=None)
    assert [(item.person, item.department) for item in tariffs.review()] == [(trainer, turnen)]
    DepartmentMembership.objects.filter(person=trainer, department=turnen).update(left_on=date(2021, 1, 1))
    assert tariffs.review() == []


def test_todo_tariff_review_and_new_bank(users, youth, child):
    _mode(AgeMode.BIRTHDATE)
    member = users["athletics_member"].person
    member.birth_date = date(1990, 1, 1)
    member.save()
    tariffs.assign(member, None, youth, by=None)
    assert "Tarif prüfen" in _texts(users)
    mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])
    assert "Neue Bankverbindung zur Kenntnis nehmen" in _texts(users)
    mandates.replace(child, "Pat Muster", IBAN, "", by=users["parent"])
    assert "2 neue Bankverbindungen zur Kenntnis nehmen" in _texts(users)
    for name in ("club_admin", "turnen_head", "parent"):
        assert not any("Tarif" in text or "Bankverbindung" in text for text in _texts(users, name)), name
    head = User.objects.get(pk=users["club_head"].pk)
    entries = {item.text: item for item in todo.collect(head)}
    assert entries["Tarif prüfen"].url == reverse("membership_tariffs") + "#tarif-pruefen"
    assert entries["2 neue Bankverbindungen zur Kenntnis nehmen"].url.startswith(reverse("membership_sepa"))


def test_todo_query_count_fixed(users, youth, turnen, child):
    _mode(AgeMode.YEAR)

    def count() -> int:
        head = User.objects.get(pk=users["club_head"].pk)
        with CaptureQueriesContext(connection) as queries:
            todo.collect(head)
        return len(queries)

    member = users["athletics_member"].person
    member.birth_date = date(1990, 1, 1)
    member.save()
    tariffs.assign(member, None, youth, by=None)
    mandates.replace(member, "Lea Muster", IBAN, "", by=users["athletics_member"])
    small = count()
    for name in ("trainer", "turnen_head", "turnen_admin"):
        person = users[name].person
        person.birth_date = date(1980, 1, 1)
        person.save()
        tariffs.assign(person, None, youth, by=None)
        mandates.replace(person, "X", IBAN, "", by=users[name])
    assert count() == small


def test_tariffs_page_lists_review(users, youth, client_for):
    _mode(AgeMode.BIRTHDATE)
    member = users["athletics_member"].person
    member.birth_date = date(1990, 1, 1)
    member.save()
    tariffs.assign(member, None, youth, by=None)
    page = client_for("club_head").get(reverse("membership_tariffs"))
    assert 'id="tarif-pruefen"' in page.text and member.display_name in page.text
    assert reverse("people:detail", args=[member.pk]) in page.text
