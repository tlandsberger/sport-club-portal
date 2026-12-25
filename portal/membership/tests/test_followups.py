"""Nacharbeiten: Änderungen außerhalb der Mitgliedschaft (Abteilungsende, Mandat), Gast erst ab Eintritt,
Eintrittsdatum beim Austritt."""

from __future__ import annotations

from datetime import date, timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from portal.core import scheduler
from portal.core.models import AuditEntry
from portal.events.models import GuestProfile
from portal.membership import mandates, resignation, services
from portal.membership.models import Mandate, NoticePeriod, NoticeRule, Resignation
from portal.people import services as people
from portal.people.models import ClubMembership, DepartmentMembership, RoleAssignment, RoleKind

from .test_decide import _all, _decide, _guest, _public

pytestmark = pytest.mark.django_db

IBAN = "DE89370400440532013000"
ADULT = date(1990, 4, 1)


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


@pytest.fixture
def rules(db):
    from portal.membership.models import MembershipSettings

    stored = MembershipSettings.load()
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.save()
    NoticeRule.objects.create(department=None, months=3, period=NoticePeriod.QUARTER)


def _adult(person):
    person.birth_date = ADULT
    person.save()
    return person


def _period(person, department):
    return DepartmentMembership.objects.get(person=person, department=department)


def _club_resignation(users):
    member = _adult(users["athletics_member"].person)
    return member, resignation.declare(member, None, by=users["athletics_member"])


# Abteilungsende außerhalb der Mitgliedschaft


def test_manual_end_on_club_date_survives_withdraw(rules, users, athletics):
    member, found = _club_resignation(users)
    period = _period(member, athletics)
    DepartmentMembership.objects.filter(pk=period.pk).update(left_on=None)
    period.refresh_from_db()
    people.leave_department(period, found.left_on, users["club_admin"])

    resignation.withdraw(found, by=users["club_head"])

    assert _period(member, athletics).left_on == found.left_on


def test_manual_change_to_club_date_survives_withdraw(rules, users, athletics):
    member, found = _club_resignation(users)
    period = _period(member, athletics)
    people.change_left_on(period, found.left_on - timedelta(days=5), users["club_admin"])
    people.change_left_on(period, found.left_on, users["club_admin"])

    resignation.withdraw(found, by=users["club_head"])

    assert _period(member, athletics).left_on == found.left_on


def test_manual_earlier_end_stays_earlier(rules, users, athletics):
    member, found = _club_resignation(users)
    early = timezone.localdate() + timedelta(days=3)
    people.change_left_on(_period(member, athletics), early, users["club_admin"])

    resignation.change_date(found, found.left_on + timedelta(days=30), by=users["club_head"])
    assert _period(member, athletics).left_on == early
    resignation.withdraw(found, by=users["club_head"])
    assert _period(member, athletics).left_on == early


def test_manual_undo_of_department_reopens_on_withdraw(rules, users, athletics):
    member, found = _club_resignation(users)
    period = _period(member, athletics)
    people.change_left_on(period, timezone.localdate() + timedelta(days=3), users["club_admin"])
    people.undo_leave(period, users["club_admin"])

    resignation.withdraw(found, by=users["club_head"])

    assert _period(member, athletics).left_on is None


def test_joining_during_club_resignation_still_reopens(rules, users, turnen):
    member, found = _club_resignation(users)
    people.join_department(member, turnen, timezone.localdate(), users["club_head"])

    resignation.withdraw(found, by=users["club_head"])

    assert _period(member, turnen).left_on is None


# Vom täglichen Job beendete Mandate


def _job_ended(users, days=5):
    """Austritt direkt gesetzt (ohne Austrittserklärung), Mandat vom Job beendet."""
    member = _adult(users["athletics_member"].person)
    mandate = mandates.record_paper(member, "Lea Muster", IBAN, "", date(2020, 1, 1), by=users["club_head"])
    people.leave_club(member, timezone.localdate() - timedelta(days=days), users["club_admin"])
    assert mandates.end_for_left_members() == 1
    return member, mandate


def _club(person):
    return ClubMembership.objects.get(person=person)


@pytest.mark.parametrize("later", [-1, 40])
def test_later_date_revives_job_ended_mandate(rules, users, later):
    member, mandate = _job_ended(users)

    people.change_left_on(_club(member), timezone.localdate() + timedelta(days=later), users["club_admin"])

    mandate.refresh_from_db()
    assert mandate.ended_on is None and mandate.ended_reason == "" and not mandate.ended_automatically
    assert AuditEntry.objects.filter(action="mandate_revive", person_id=member.pk).exists()


def test_undo_revives_job_ended_mandate(rules, users):
    member, mandate = _job_ended(users)
    day = timezone.localdate()
    ClubMembership.objects.filter(person=member).update(left_on=day)
    Mandate.objects.filter(pk=mandate.pk).update(ended_on=day)

    people.undo_leave(_club(member), users["club_admin"])

    mandate.refresh_from_db()
    assert mandate.ended_on is None


def test_earlier_date_and_rejoin_keep_mandate_ended(rules, users):
    member, mandate = _job_ended(users)
    people.change_left_on(_club(member), timezone.localdate() - timedelta(days=9), users["club_admin"])
    people.join_club(member, timezone.localdate(), users["club_admin"])
    mandate.refresh_from_db()
    assert mandate.ended_on is not None


def test_newer_mandate_blocks_revival(rules, users):
    member, mandate = _job_ended(users)
    Mandate.objects.create(
        person=member, reference="M-2000-00001", granted_on=date(2020, 1, 1), ended_on=date(2020, 2, 1)
    )

    people.change_left_on(_club(member), timezone.localdate() + timedelta(days=40), users["club_admin"])

    mandate.refresh_from_db()
    assert mandate.ended_on is not None


def test_mandate_ended_for_another_reason_stays_ended(rules, users):
    member, mandate = _job_ended(users)
    Mandate.objects.filter(pk=mandate.pk).update(ended_automatically=False, ended_reason="Sonstiges")

    people.change_left_on(_club(member), timezone.localdate() + timedelta(days=40), users["club_admin"])

    mandate.refresh_from_db()
    assert mandate.ended_on is not None


# Über die technische Verwaltung


def _admin_left_on(client, membership, day):
    data = {"person": membership.person_id, "joined_on": membership.joined_on.isoformat(), "left_on": day.isoformat()}
    if isinstance(membership, DepartmentMembership):
        data["department"] = membership.department_id
    else:
        data["member_number"] = ""
    name = f"admin:people_{type(membership)._meta.model_name}_change"
    assert client.post(reverse(name, args=[membership.pk]), data).status_code == 302


def test_admin_department_end_survives_withdraw(rules, users, athletics, client_for):
    member, found = _club_resignation(users)
    early = timezone.localdate() + timedelta(days=3)
    _admin_left_on(client_for("club_admin"), _period(member, athletics), early)

    resignation.withdraw(found, by=users["club_head"])

    assert _period(member, athletics).left_on == early


def test_admin_later_date_revives_mandate(rules, users, client_for):
    member, mandate = _job_ended(users)
    _admin_left_on(client_for("club_admin"), _club(member), timezone.localdate() + timedelta(days=40))

    mandate.refresh_from_db()
    assert mandate.ended_on is None


# Gast


def _is_guest(person):
    return RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST).exists()


def test_guest_stays_until_membership_begins(open_club, users):
    guest = _guest()
    found = _public(open_club)
    start = timezone.localdate() + timedelta(days=20)
    _decide(found, users["club_head"], items=_all(found, day=start), target=guest)

    assert _is_guest(guest) and GuestProfile.objects.filter(person=guest).exists()
    assert services.end_guests_of_new_members(start - timedelta(days=1)) == 0
    assert _is_guest(guest)
    assert services.end_guests_of_new_members(start) == 1
    assert not _is_guest(guest) and not GuestProfile.objects.filter(person=guest).exists()
    assert services.end_guests_of_new_members(start) == 0
    assert services.end_guests_of_new_members_job in scheduler._daily


def test_job_leaves_other_guest_members_alone(users):
    guest = _guest()
    people.join_club(guest, timezone.localdate(), users["club_head"])
    assert services.end_guests_of_new_members() == 0
    assert _is_guest(guest)


# Eintrittsdatum beim Austritt


def test_resignation_keeps_joined_on(rules, users, athletics, client_for):
    member = _adult(users["athletics_member"].person)
    department = resignation.declare(member, athletics, by=users["athletics_member"])
    club = resignation.declare(member, None, by=users["athletics_member"])
    assert department.joined_on == club.joined_on == date(2020, 1, 1)
    ClubMembership.objects.filter(person=member).update(joined_on=date(2030, 1, 1), left_on=None)

    rows = services.export_person(member, full_iban=False)["Austritte"]
    assert [row["Mitglied seit"] for row in rows] == ["2020-01-01", "2020-01-01"]
    page = client_for("club_head").get(reverse("membership_resignations"))
    assert "Mitglied seit 01.01.2020" in page.text


def test_migration_fills_joined_on(users, athletics):
    member = users["athletics_member"].person
    period = _period(member, athletics)
    DepartmentMembership.objects.filter(pk=period.pk).update(joined_on=date(2021, 3, 1))
    make = lambda **kw: Resignation.objects.create(person=member, received_on=date(2026, 1, 1), **kw)  # noqa: E731
    club = make(left_on=date(2026, 3, 31))
    department = make(left_on=date(2026, 3, 31), department=athletics, department_membership=period)
    overwritten = make(left_on=date(2019, 3, 31))  # vor dem heutigen Eintritt: unbekannt
    mandate = Mandate.objects.create(
        person=member,
        reference="M-2000-00001",
        granted_on=date(2020, 1, 1),
        ended_on=date(2020, 2, 1),
        ended_reason=mandates.MEMBERSHIP_ENDED,
    )

    import_module("portal.membership.migrations.0002_followups").fill(apps, None)

    for row in (club, department, overwritten, mandate):
        row.refresh_from_db()
    assert club.joined_on == date(2020, 1, 1) and department.joined_on == date(2021, 3, 1)
    assert overwritten.joined_on is None and mandate.ended_automatically
