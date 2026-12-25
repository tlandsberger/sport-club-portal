"""Austritt nach den Kündigungsregeln (``resignation``): Austrittsdatum, Erklären, Datum ändern, Zurücknehmen,
Eingangsbestätigung, Protokoll und Hooks."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.membership import resignation, signals
from portal.membership.models import NoticePeriod, NoticeRule, Resignation
from portal.people.models import ClubMembership, DepartmentMembership
from portal.people.services import MembershipError

pytestmark = pytest.mark.django_db

# Feste Tage in der Zukunft, relativ zu heute (Austritte lassen sich nur bis zum Austrittsdatum zurücknehmen).
Y = timezone.localdate().year + 4

ADULT = date(1990, 4, 1)


def _today() -> date:
    return timezone.localdate()


def _club_rule(months: int = 3, period: str = NoticePeriod.QUARTER, text: str = "Kündigung bis drei Monate vorher."):
    return NoticeRule.objects.create(department=None, months=months, period=period, text=text)


def _adult(person):
    person.birth_date = ADULT
    person.save()
    return person


def _club(person) -> ClubMembership:
    return ClubMembership.objects.get(person=person)


def _period(person, department) -> DepartmentMembership:
    return DepartmentMembership.objects.get(person=person, department=department)


@pytest.mark.parametrize(
    ("months", "period", "received", "expected"),
    [
        (3, NoticePeriod.QUARTER, date(2027, 1, 15), date(2027, 6, 30)),
        (0, NoticePeriod.MONTH, date(2027, 1, 31), date(2027, 1, 31)),
        (3, NoticePeriod.YEAR, date(2027, 9, 30), date(2027, 12, 31)),
        (3, NoticePeriod.YEAR, date(2027, 10, 2), date(2028, 12, 31)),
        (1, NoticePeriod.HALF_YEAR, date(2027, 5, 31), date(2027, 6, 30)),
        (1, NoticePeriod.HALF_YEAR, date(2027, 6, 1), date(2027, 12, 31)),
        (3, NoticePeriod.MONTH, date(2027, 11, 30), date(2028, 2, 29)),
        (24, NoticePeriod.QUARTER, date(2027, 2, 1), date(2029, 3, 31)),
    ],
)
def test_leave_date(months, period, received, expected):
    _club_rule(months, period)
    assert resignation.leave_date(None, received) == expected


def test_leave_date_department_rule_before_club_rule(turnen, athletics):
    _club_rule(3, NoticePeriod.YEAR)
    NoticeRule.objects.create(department=turnen, months=1, period=NoticePeriod.MONTH)
    assert resignation.notice_rule_for(turnen).department == turnen
    assert resignation.notice_rule_for(athletics).department is None
    assert resignation.leave_date(turnen, date(2027, 1, 15)) == date(2027, 2, 28)
    assert resignation.leave_date(athletics, date(2027, 1, 15)) == date(2027, 12, 31)


def test_leave_date_without_rules(turnen):
    assert resignation.notice_rule_for(None) is None and resignation.notice_rule_for(turnen) is None
    with pytest.raises(MembershipError, match="keine Kündigungsregeln"):
        resignation.leave_date(turnen, date(2027, 1, 15))


def test_club_resignation_ends_departments_same_date(users, turnen, athletics):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    DepartmentMembership.objects.create(person=member, department=turnen, joined_on=date(2020, 1, 1))
    found = resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 1, 15))
    assert found.left_on == date(Y, 6, 30) and found.received_on == date(Y, 1, 15)
    assert found.declared_by == users["athletics_member"] and not found.by_head
    assert _club(member).left_on == date(Y, 6, 30)
    assert {p.left_on for p in member.department_memberships.all()} == {date(Y, 6, 30)}
    assert sorted(entry["id"] for entry in found.ended_departments) == sorted(
        member.department_memberships.values_list("pk", flat=True)
    )
    assert all(entry["left_on"] is None for entry in found.ended_departments)


def test_department_resignation(users, athletics):
    _club_rule()
    NoticeRule.objects.create(department=athletics, months=1, period=NoticePeriod.MONTH)
    member = _adult(users["athletics_member"].person)
    found = resignation.declare(member, athletics, by=users["athletics_member"], received=date(Y, 1, 15))
    assert found.left_on == date(Y, 2, 28) and found.department == athletics
    assert found.department_membership == _period(member, athletics)
    assert _period(member, athletics).left_on == date(Y, 2, 28)
    assert _club(member).left_on is None


def test_department_date_capped_by_club_date(users, athletics):
    """Wirkt der Vereinsaustritt früher, endet die Abteilung höchstens mit dem Verein; nimmt die Vereinsleitung den
    Vereinsaustritt zurück, gilt wieder das Datum der Abteilung."""
    _club_rule(3, NoticePeriod.QUARTER)
    NoticeRule.objects.create(department=athletics, months=3, period=NoticePeriod.YEAR)
    member = _adult(users["athletics_member"].person)
    user = users["athletics_member"]
    club = resignation.declare(member, None, by=user, received=date(Y, 1, 15))
    department = resignation.declare(member, athletics, by=user, received=date(Y, 1, 20))
    assert club.left_on == date(Y, 6, 30)
    assert department.left_on == date(Y, 6, 30)
    assert _period(member, athletics).left_on == date(Y, 6, 30)
    resignation.withdraw(club, by=users["club_head"])
    assert _club(member).left_on is None
    assert _period(member, athletics).left_on == date(Y, 12, 31)
    department.refresh_from_db()
    assert department.left_on == date(Y, 12, 31) and not department.is_withdrawn


def test_club_resignation_after_department_resignation(users, athletics):
    """Umgekehrte Reihenfolge: Der Vereinsaustritt zieht die Abteilung vor; Zurücknehmen stellt ihr Datum wieder
    her."""
    _club_rule(3, NoticePeriod.QUARTER)
    NoticeRule.objects.create(department=athletics, months=3, period=NoticePeriod.YEAR)
    member = _adult(users["athletics_member"].person)
    user = users["athletics_member"]
    department = resignation.declare(member, athletics, by=user, received=date(Y, 1, 20))
    club = resignation.declare(member, None, by=user, received=date(Y, 1, 25))
    department.refresh_from_db()
    assert department.left_on == date(Y, 6, 30)
    assert club.ended_departments == [{"id": _period(member, athletics).pk, "left_on": f"{Y}-12-31"}]
    resignation.withdraw(club, by=users["club_head"])
    department.refresh_from_db()
    assert _period(member, athletics).left_on == date(Y, 12, 31) == department.left_on


def test_minor_cannot_declare_self(users, child):
    _club_rule()
    child_user = _user_of(child)
    with pytest.raises(PermissionDenied):
        resignation.declare(child, None, by=child_user)
    assert _club(child).left_on is None
    found = resignation.declare(child, None, by=users["parent"])
    assert _club(child).left_on == found.left_on and not found.by_head


def test_adult_and_representative_may_declare(users, child, turnen):
    _club_rule()
    child.birth_date = ADULT  # inzwischen volljährig, Vertretung besteht noch
    child.save()
    assert resignation.can_declare(_user_of(child), child)
    assert resignation.can_declare(users["parent"], child)
    assert not resignation.can_declare(users["trainer"], child)
    assert not resignation.can_declare(users["club_admin"], child)
    assert not resignation.can_declare(users["turnen_head"], child)
    assert resignation.can_declare(users["club_head"], child)
    with pytest.raises(PermissionDenied):
        resignation.declare(child, turnen, by=users["club_admin"])
    found = resignation.declare(child, turnen, by=users["club_head"], received=date(Y, 1, 15))
    assert found.by_head


def _user_of(person):
    from portal.accounts.tests.factories import make_user

    user = make_user(f"p{person.pk}@example.org", person=person)
    person.refresh_from_db()
    return user


def test_double_declaration_message(users, athletics):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    user = users["athletics_member"]
    resignation.declare(member, None, by=user)
    with pytest.raises(MembershipError, match=r"^Der Austritt ist bereits erklärt\.$"):
        resignation.declare(member, None, by=users["club_head"])
    resignation.declare(member, athletics, by=user)
    with pytest.raises(MembershipError, match=r"^Der Austritt ist bereits erklärt\.$"):
        resignation.declare(member, athletics, by=user)
    assert Resignation.objects.count() == 2


def test_not_a_member(users, turnen):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    with pytest.raises(MembershipError, match="nicht Mitglied"):
        resignation.declare(member, turnen, by=users["athletics_member"])
    parent = _adult(users["parent"].person)
    with pytest.raises(MembershipError, match="kein Vereinsmitglied"):
        resignation.declare(parent, None, by=users["parent"])


def test_withdraw_restores_only_ended(users, turnen, athletics):
    """Nur die Abteilungen, die dieser Austritt beendet hat; eine schon vorher beendete bleibt beendet."""
    _club_rule()
    member = _adult(users["athletics_member"].person)
    old = DepartmentMembership.objects.create(
        person=member, department=turnen, joined_on=date(2020, 1, 1), left_on=date(2022, 12, 31)
    )
    found = resignation.declare(member, None, by=users["athletics_member"])
    assert [entry["id"] for entry in found.ended_departments] == [_period(member, athletics).pk]
    resignation.withdraw(found, by=users["club_head"])
    found.refresh_from_db()
    old.refresh_from_db()
    assert found.is_withdrawn
    assert _club(member).left_on is None and _period(member, athletics).left_on is None
    assert old.left_on == date(2022, 12, 31)
    with pytest.raises(MembershipError, match="bereits zurückgenommen"):
        resignation.withdraw(found, by=users["club_head"])
    # Danach lässt sich der Austritt neu erklären.
    resignation.declare(member, None, by=users["athletics_member"])


def test_withdraw_department(users, athletics):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    found = resignation.declare(member, athletics, by=users["athletics_member"])
    resignation.withdraw(found, by=users["club_head"])
    assert _period(member, athletics).left_on is None


def test_withdraw_only_until_leave_date(users):
    _club_rule(0, NoticePeriod.MONTH)
    member = _adult(users["athletics_member"].person)
    found = resignation.declare(member, None, by=users["club_head"], received=_today() - timedelta(days=62))
    assert found.left_on < _today()
    with pytest.raises(MembershipError, match="bis zum Austrittsdatum"):
        resignation.withdraw(found, by=users["club_head"])


def test_only_head_withdraws_changes_acknowledges(users):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    found = resignation.declare(member, None, by=users["athletics_member"])
    for name in ("club_admin", "athletics_member", "turnen_head"):
        with pytest.raises(PermissionDenied):
            resignation.withdraw(found, by=users[name])
        with pytest.raises(PermissionDenied):
            resignation.change_date(found, date(Y + 1, 1, 1), by=users[name])
        with pytest.raises(PermissionDenied):
            resignation.acknowledge(found, by=users[name])
    found.refresh_from_db()
    assert not found.is_withdrawn and found.acknowledged_at is None


def test_change_date(users, turnen, athletics):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    DepartmentMembership.objects.create(person=member, department=turnen, joined_on=date(2020, 1, 1))
    found = resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 1, 15))
    head = users["club_head"]
    resignation.change_date(found, date(Y, 3, 31), by=head)
    found.refresh_from_db()
    assert found.left_on == date(Y, 3, 31) == _club(member).left_on
    assert {p.left_on for p in member.department_memberships.all()} == {date(Y, 3, 31)}
    resignation.change_date(found, date(Y, 9, 30), by=head)
    assert {p.left_on for p in member.department_memberships.all()} == {date(Y, 9, 30)}
    assert _club(member).left_on == date(Y, 9, 30)
    with pytest.raises(MembershipError, match="vor dem Eintritt"):
        resignation.change_date(found, date(2019, 1, 1), by=head)
    entry = AuditEntry.objects.filter(action="resignation_change", person_id=member.pk).latest("pk")
    assert f"30.09.{Y}" in entry.summary


def test_change_department_date_respects_club(users, athletics):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    department = resignation.declare(member, athletics, by=users["athletics_member"], received=date(Y, 1, 15))
    resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 4, 15))
    head = users["club_head"]
    with pytest.raises(MembershipError, match="Vereinsaustritt"):
        resignation.change_date(department, date(Y + 1, 3, 31), by=head)
    resignation.change_date(department, date(Y, 4, 30), by=head)
    assert _period(member, athletics).left_on == date(Y, 4, 30)


def test_acknowledge(users):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    found = resignation.declare(member, None, by=users["athletics_member"])
    resignation.acknowledge(found, by=users["club_head"])
    found.refresh_from_db()
    assert found.acknowledged_at is not None
    assert AuditEntry.objects.filter(action="resignation_acknowledge", person_id=member.pk).exists()


def test_audit_entries(users, athletics):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    found = resignation.declare(member, None, by=users["athletics_member"])
    entry = AuditEntry.objects.get(action="resignation_declare")
    assert entry.area == "membership" and entry.person_id == member.pk
    assert entry.actor == users["athletics_member"]
    assert AuditEntry.objects.filter(action="club_leave", person_id=member.pk).exists()
    resignation.withdraw(found, by=users["club_head"])
    assert AuditEntry.objects.filter(action="resignation_withdraw", person_id=member.pk).exists()
    assert AuditEntry.objects.filter(action="club_leave_undo", person_id=member.pk).exists()
    assert AuditEntry.objects.filter(action="department_leave_undo", person_id=member.pk).exists()


def test_confirmation_mail_to_person_or_representatives(
    users, child, athletics, mailoutbox, django_capture_on_commit_callbacks
):
    _club_rule(text="Bitte gib deine Vereinskleidung zurück.")
    member = _adult(users["athletics_member"].person)
    with django_capture_on_commit_callbacks(execute=True):
        found = resignation.declare(member, None, by=users["athletics_member"])
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == [users["athletics_member"].email]
    assert "Eingangsbestätigung" in mail.subject
    body = mail.body
    assert found.left_on.strftime("%d.%m.%Y") in body and "Leichtathletik" in body
    assert "Vereinskleidung" in body
    for secret in ("IBAN", "BIC", "Kontoinhaber", "Mandat"):
        assert secret not in body and secret not in mail.alternatives[0][0]
    mailoutbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        resignation.declare(child, None, by=users["parent"])
    assert [m.to for m in mailoutbox] == [[users["parent"].email]]


def test_confirmation_mail_without_user_goes_to_person_address(
    users, child, mailoutbox, django_capture_on_commit_callbacks
):
    _club_rule()
    child.representatives.all().delete()
    child.birth_date = ADULT
    child.email = "kim@example.org"
    child.save()
    with django_capture_on_commit_callbacks(execute=True):
        resignation.declare(child, None, by=users["club_head"], received=date(Y, 1, 15))
    assert [m.to for m in mailoutbox] == [["kim@example.org"]]


def test_hooks_for_mandates(users):
    _club_rule()
    member = _adult(users["athletics_member"].person)
    seen: list[tuple[str, int]] = []
    hooks = {
        "declared": signals.resignation_declared,
        "date_changed": signals.resignation_date_changed,
        "withdrawn": signals.resignation_withdrawn,
    }
    receivers = {}
    for name, signal in hooks.items():

        def receiver(sender, resignation, _name=name, **kwargs):
            seen.append((_name, resignation.pk))

        receivers[name] = receiver
        signal.connect(receiver)
    try:
        found = resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 1, 15))
        resignation.change_date(found, date(Y, 9, 30), by=users["club_head"])
        resignation.withdraw(found, by=users["club_head"])
    finally:
        for name, signal in hooks.items():
            signal.disconnect(receivers[name])
    assert seen == [("declared", found.pk), ("date_changed", found.pk), ("withdrawn", found.pk)]


def test_change_and_withdraw_restore_department_with_own_earlier_date(users, athletics):
    """Fix-Runde 1 (a): Eine Abteilung mit eigenem früheren Austritt, die das Vorziehen des Vereinsdatums kappt,
    bekommt beim Zurückverlegen und Zurücknehmen ihr eigenes Datum zurück."""
    _club_rule(3, NoticePeriod.QUARTER)
    NoticeRule.objects.create(department=athletics, months=2, period=NoticePeriod.MONTH)
    member = _adult(users["athletics_member"].person)
    user, head = users["athletics_member"], users["club_head"]
    department = resignation.declare(member, athletics, by=user, received=date(Y, 1, 15))
    club = resignation.declare(member, None, by=user, received=date(Y, 1, 15))
    assert department.left_on == date(Y, 3, 31) and club.left_on == date(Y, 6, 30)
    resignation.change_date(club, date(Y, 2, 28), by=head)
    assert _period(member, athletics).left_on == date(Y, 2, 28)
    resignation.change_date(club, date(Y, 6, 30), by=head)
    assert _period(member, athletics).left_on == date(Y, 3, 31)
    resignation.change_date(club, date(Y, 2, 28), by=head)
    resignation.withdraw(club, by=head)
    department.refresh_from_db()
    assert _club(member).left_on is None
    assert _period(member, athletics).left_on == date(Y, 3, 31) == department.left_on


def test_withdraw_restores_department_joined_after_declaration(users, turnen):
    """Fix-Runde 1 (b): Eine nach der Erklärung beigetretene Abteilung endet mit dem Verein und läuft nach dem
    Zurücknehmen wieder offen; beim Verlegen folgt sie dem Vereinsdatum."""
    from portal.people.services import join_department

    _club_rule()
    member = _adult(users["athletics_member"].person)
    head = users["club_head"]
    club = resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 1, 15))
    joined = join_department(member, turnen, _today(), by=head)
    assert joined.left_on == date(Y, 6, 30)
    resignation.change_date(club, date(Y, 9, 30), by=head)
    joined.refresh_from_db()
    assert joined.left_on == date(Y, 9, 30)
    resignation.withdraw(club, by=head)
    joined.refresh_from_db()
    assert joined.left_on is None and _club(member).left_on is None


def test_department_declared_after_joining_late_keeps_own_date(users, turnen):
    """Nach der Vereinserklärung beigetreten und selbst früher ausgetreten: Zurücknehmen des Vereinsaustritts lässt
    das eigene Datum der Abteilung stehen."""
    from portal.people.services import join_department

    _club_rule(3, NoticePeriod.YEAR)
    NoticeRule.objects.create(department=turnen, months=1, period=NoticePeriod.MONTH)
    member = _adult(users["athletics_member"].person)
    user, head = users["athletics_member"], users["club_head"]
    club = resignation.declare(member, None, by=user, received=date(Y, 1, 15))
    join_department(member, turnen, _today(), by=head)
    department = resignation.declare(member, turnen, by=user, received=date(Y, 1, 15))
    assert department.left_on == date(Y, 2, 28)
    resignation.withdraw(club, by=head)
    assert _period(member, turnen).left_on == date(Y, 2, 28)


def test_head_entry_counts_as_acknowledged(users, child):
    _club_rule()
    entered = resignation.declare(child, None, by=users["club_head"], received=date(Y, 1, 15))
    assert entered.by_head and entered.acknowledged_at is not None
    member = _adult(users["athletics_member"].person)
    own = resignation.declare(member, None, by=users["athletics_member"])
    assert not own.by_head and own.acknowledged_at is None


def test_change_and_withdraw_send_mail(users, child, mailoutbox, django_capture_on_commit_callbacks):
    _club_rule()
    found = resignation.declare(child, None, by=users["parent"], received=date(Y, 1, 15))
    head = users["club_head"]
    with django_capture_on_commit_callbacks(execute=True):
        resignation.change_date(found, date(Y, 9, 30), by=head)
    assert [m.to for m in mailoutbox] == [[users["parent"].email]]
    assert "Austrittsdatum geändert" in mailoutbox[0].subject
    assert f"30.09.{Y}" in mailoutbox[0].body and "Turnen" in mailoutbox[0].body
    with django_capture_on_commit_callbacks(execute=True):
        resignation.withdraw(found, by=head)
    assert len(mailoutbox) == 2
    assert "Austritt zurückgenommen" in mailoutbox[1].subject
    assert "zurückgenommen" in mailoutbox[1].body
    for mail in mailoutbox:
        for secret in ("IBAN", "BIC", "Kontoinhaber", "Mandat"):
            assert secret not in mail.body and secret not in mail.alternatives[0][0]


def test_is_minor_only_with_known_birth_date(users, child):
    from portal.membership import rights

    assert rights.is_minor(child)
    member = users["athletics_member"].person
    assert member.birth_date is None and not rights.is_minor(member)
    assert not rights.is_minor(_adult(users["parent"].person))


def test_person_without_birth_date_declares_self(users):
    _club_rule()
    member = users["athletics_member"].person
    assert member.birth_date is None
    found = resignation.declare(member, None, by=users["athletics_member"])
    assert not found.by_head


def test_withdraw_keeps_department_ended_independently_on_same_date(users, turnen):
    """Fix-Runde 2: Eine Abteilung, die die Vereinsverwaltung schon zum selben Datum beendet hat, bleibt nach dem
    Zurücknehmen und Verlegen des Vereinsaustritts beendet."""
    from portal.people.services import leave_department

    _club_rule()
    member = _adult(users["athletics_member"].person)
    head = users["club_head"]
    gym = DepartmentMembership.objects.create(person=member, department=turnen, joined_on=date(2020, 1, 1))
    leave_department(gym, date(Y, 6, 30), by=head)
    club = resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 1, 15))
    assert club.left_on == date(Y, 6, 30)
    resignation.change_date(club, date(Y, 9, 30), by=head)
    gym.refresh_from_db()
    assert gym.left_on == date(Y, 6, 30)
    resignation.withdraw(club, by=head)
    gym.refresh_from_db()
    assert gym.left_on == date(Y, 6, 30)
    assert _club(member).left_on is None


def test_withdraw_keeps_department_ended_independently_when_club_moved_to_its_date(users, turnen):
    """Nachprüfung Runde 2: Wird der Vereinsaustritt genau auf das eigene Datum einer unabhängig beendeten Abteilung
    vorgezogen, bleibt sie beim Zurücknehmen beendet."""
    from portal.people.services import leave_department

    _club_rule()
    member = _adult(users["athletics_member"].person)
    head = users["club_head"]
    gym = DepartmentMembership.objects.create(person=member, department=turnen, joined_on=date(2020, 1, 1))
    leave_department(gym, date(Y, 3, 31), by=head)
    club = resignation.declare(member, None, by=users["athletics_member"], received=date(Y, 1, 15))
    resignation.change_date(club, date(Y, 3, 31), by=head)
    resignation.withdraw(club, by=head)
    gym.refresh_from_db()
    assert gym.left_on == date(Y, 3, 31)
    assert _club(member).left_on is None


def test_change_date_unchanged_does_nothing(users, child, mailoutbox, django_capture_on_commit_callbacks):
    _club_rule()
    found = resignation.declare(child, None, by=users["parent"], received=date(Y, 1, 15))
    mailoutbox.clear()
    before = AuditEntry.objects.count()
    with django_capture_on_commit_callbacks(execute=True):
        resignation.change_date(found, found.left_on, by=users["club_head"])
    assert mailoutbox == [] and AuditEntry.objects.count() == before
