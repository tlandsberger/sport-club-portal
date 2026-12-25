"""Gäste nach 90 Tagen ohne Termin löschen; Gastdaten in der Auskunft (Spec 6.11, 7)."""

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from portal.core import audit
from portal.core.models import Area, AuditEntry
from portal.events import guests, services
from portal.events.models import EventFavorite, GuestProfile, Participation, ParticipationStatus
from portal.people.models import DepartmentProfile, Person, RoleAssignment, RoleKind

from .factories import event_of, member, occurrence, participation, represent, role, today, user_of

pytestmark = pytest.mark.django_db


def guest(department=None, *, days_ago=None, status=ParticipationStatus.REGISTERED, role_days=200, first="Gina"):
    """Gast mit Gastdaten und Rolle Gast beim Veranstalter; mit ``days_ago`` eine Teilnahme an einem Termin vor so
    vielen Tagen. Die Rolle ist ``role_days`` Tage alt."""
    person = Person.objects.create(first_name=first, last_name="Gast", email="gina@example.org")
    GuestProfile.objects.create(
        person=person, home_club="SV Nachbarort", emergency_contact="Mutter", guardians="Gerda Gast"
    )
    role(person, RoleKind.GUEST, department)
    # Mittags Ortszeit, damit Uhrzeit und Sommerzeitwechsel den Kalendertag nicht verschieben.
    created = timezone.make_aware(datetime.combine(today() - timedelta(days=role_days), time(12)))
    RoleAssignment.objects.filter(person=person).update(created_at=created)
    if days_ago is not None:
        occ = occurrence(event_of(department), day=today() - timedelta(days=days_ago))
        participation(occ, person, status=status)
    return person


def is_guest_role(person):
    return RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST).exists()


def test_guest_role_ends_after_90_days(turnen):
    old = guest(turnen, days_ago=91)
    boundary = guest(turnen, days_ago=90, first="Grenze")
    role(old, RoleKind.TRAINER, turnen)  # andere Rolle: Person bleibt, nur die Rolle Gast endet

    assert guests.cleanup() == 0  # niemand gelöscht

    assert Person.objects.filter(pk=old.pk).exists() and not is_guest_role(old)
    assert not GuestProfile.objects.filter(person=old).exists()
    assert RoleAssignment.objects.filter(person=old, kind=RoleKind.TRAINER).exists()
    assert is_guest_role(boundary)


def test_role_without_participation_counts_from_creation(turnen):
    fresh = guest(turnen, role_days=30)
    old = guest(turnen, role_days=91, first="Olga")
    guests.cleanup()
    assert Person.objects.filter(pk=fresh.pk).exists() and is_guest_role(fresh)
    assert not Person.objects.filter(pk=old.pk).exists()


def test_pending_participation_does_not_count_but_cancelled_does(turnen):
    pending = guest(turnen, days_ago=-5, status=ParticipationStatus.PENDING)  # künftiger, unbestätigter Termin
    cancelled = guest(turnen, days_ago=10, status=ParticipationStatus.CANCELLED, first="Carla")
    guests.cleanup()
    assert not Person.objects.filter(pk=pending.pk).exists()
    assert Person.objects.filter(pk=cancelled.pk).exists() and is_guest_role(cancelled)


def test_person_deleted_when_last_role(turnen):
    person = guest(turnen, days_ago=120)
    occ = occurrence(event_of(turnen), day=today() - timedelta(days=100))
    participation(occ, person, status=ParticipationStatus.CANCELLED)
    EventFavorite.objects.create(person=person, event=occ.event)
    DepartmentProfile.objects.create(person=person, department=turnen, values={})
    audit.log(Area.EVENTS, "guest_add", "Gast eingetragen", actor=None, person_id=person.pk)
    pk = person.pk

    assert guests.cleanup() == 1

    assert not Person.objects.filter(pk=pk).exists()
    assert not Participation.objects.filter(person_id=pk).exists()
    assert not GuestProfile.objects.filter(person_id=pk).exists()
    assert not EventFavorite.objects.filter(person_id=pk).exists()
    assert not DepartmentProfile.objects.filter(person_id=pk).exists()
    assert not RoleAssignment.objects.filter(person_id=pk).exists()


def test_person_kept_when_member_or_other_role(turnen):
    club_member = guest(turnen, days_ago=100, first="Vera")
    from portal.people.models import ClubMembership

    ClubMembership.objects.create(person=club_member, joined_on=today() - timedelta(days=10))
    other_role = guest(turnen, days_ago=100, first="Olaf")
    role(other_role, RoleKind.TRAINER, turnen)
    with_user = guest(turnen, days_ago=100, first="Uwe")
    user_of(with_user)
    representative = guest(turnen, days_ago=100, first="Rita")
    represent(representative, member(turnen, first="Kind"))
    represented = guest(turnen, days_ago=100, first="Klein")
    represent(member(turnen, first="Elter"), represented)
    kept = [club_member, other_role, with_user, representative, represented]

    assert guests.cleanup() == 0  # niemand gelöscht

    for person in kept:
        assert Person.objects.filter(pk=person.pk).exists(), person
        assert not is_guest_role(person) and not GuestProfile.objects.filter(person=person).exists()
        assert Participation.objects.filter(person=person).exists()


def test_guest_with_recent_occurrence_kept(turnen):
    recent = guest(turnen, days_ago=91)
    occ = occurrence(event_of(), day=today() - timedelta(days=89))  # anderer Veranstalter, Termin zählt für die Person
    participation(occ, recent, status=ParticipationStatus.WAITLIST)
    upcoming = guest(turnen, days_ago=-3, first="Bald")

    assert guests.cleanup() == 0

    for person in (recent, upcoming):
        assert Person.objects.filter(pk=person.pk).exists() and is_guest_role(person)
        assert GuestProfile.objects.filter(person=person).exists()


def test_cleanup_idempotent_and_on_given_day(turnen):
    person = guest(turnen, days_ago=60)
    assert guests.cleanup(today() + timedelta(days=30)) == 0
    assert guests.cleanup(today() + timedelta(days=31)) == 1
    assert guests.cleanup(today() + timedelta(days=31)) == 0
    assert not Person.objects.filter(pk=person.pk).exists()


def test_cleanup_audit(turnen):
    deleted = guest(turnen, days_ago=100)
    kept = guest(turnen, days_ago=100, first="Olaf")
    role(kept, RoleKind.TRAINER, turnen)
    audit.log(Area.EVENTS, "guest_add", "Gast Gina Gast eingetragen", actor=None, person_id=deleted.pk)
    deleted_pk = deleted.pk

    guests.cleanup()

    # Gelöschte Person: frühere Einträge weg, nur ein Eintrag ohne Namen über das Löschen.
    (entry,) = AuditEntry.objects.filter(person_id=deleted_pk)
    assert entry.action == "guest_delete" and entry.actor is None
    assert "Gina" not in entry.summary and "Gast" in entry.summary
    # Bleibende Person: Ende der Rolle und Löschen der Gastdaten protokolliert, ohne Handelnden.
    entries = AuditEntry.objects.filter(person_id=kept.pk)
    assert entries.filter(action="role_remove", actor__isnull=True).exists()
    assert entries.filter(action="guest_data_delete", actor__isnull=True).exists()


def test_cleanup_job_registered():
    from portal.core import scheduler

    assert guests.cleanup_job in scheduler._daily


def test_export_person_contains_guest_data_without_token(turnen):
    person = guest(turnen)
    profile = person.guest_profile
    profile.via_link = True
    profile.consent_at = profile.confirmed_at = timezone.now()
    profile.save()

    data = services.export_person(person)

    exported = data["Gastdaten"]
    assert exported["Heimatverein"] == "SV Nachbarort"
    assert exported["Notfallkontakt"] == "Mutter"
    assert exported["Erziehungsberechtigte"] == "Gerda Gast"
    assert exported["Über den Anmeldelink"] is True
    assert exported["Datenschutzhinweis zugestimmt am"] and exported["Bestätigt am"]
    assert profile.token not in str(data)
    assert services.export_person(member(turnen))["Gastdaten"] is None


# Nachbesserung


def test_cleanup_unconfirmed_leaves_neutral_audit_entry(turnen):
    person = guest(turnen, days_ago=-3, status=ParticipationStatus.PENDING, role_days=0)
    GuestProfile.objects.filter(person=person).update(via_link=True, created_at=timezone.now() - timedelta(hours=25))
    audit.log(Area.EVENTS, "guest_signup", "Gina Gast angemeldet", actor=None, person_id=person.pk)
    pk = person.pk

    assert guests.cleanup_unconfirmed() == 1

    (entry,) = AuditEntry.objects.filter(person_id=pk)
    assert entry.action == "guest_unconfirmed_delete" and entry.actor is None
    assert "Gina" not in entry.summary


def test_participation_added_meanwhile_prevents_deletion(turnen, monkeypatch):
    person = guest(turnen, days_ago=100)
    original = guests._expired_roles
    calls = []

    def scan_then_register(day, person_ids=None):
        found = original(day, person_ids)
        if not calls:  # nach der Ermittlung, vor dem Löschen: neue Teilnahme
            participation(occurrence(event_of(turnen), days=5), person)
        calls.append(person_ids)
        return found

    monkeypatch.setattr(guests, "_expired_roles", scan_then_register)

    assert guests.cleanup() == 0

    assert len(calls) == 2
    assert Person.objects.filter(pk=person.pk).exists() and is_guest_role(person)
    assert GuestProfile.objects.filter(person=person).exists()


def test_department_profile_of_expired_organizer_dropped_when_kept(turnen, athletics):
    unrelated = guest(turnen, days_ago=100)
    role(unrelated, RoleKind.TRAINER, athletics)  # Bezug nur zu einer anderen Abteilung
    DepartmentProfile.objects.create(person=unrelated, department=turnen, values={"x": 1})
    DepartmentProfile.objects.create(person=unrelated, department=athletics, values={"y": 1})
    related = guest(turnen, days_ago=100, first="Tina")
    role(related, RoleKind.TRAINER, turnen)  # Rolle beim Veranstalter: Profil bleibt
    DepartmentProfile.objects.create(person=related, department=turnen, values={"x": 1})
    member_there = guest(turnen, days_ago=100, first="Mona")
    from portal.people.models import ClubMembership, DepartmentMembership

    ClubMembership.objects.create(person=member_there, joined_on=today() - timedelta(days=400))
    DepartmentMembership.objects.create(
        person=member_there, department=turnen, joined_on=today() - timedelta(days=400), left_on=today()
    )
    DepartmentProfile.objects.create(person=member_there, department=turnen, values={"x": 1})

    assert guests.cleanup() == 0

    assert not DepartmentProfile.objects.filter(person=unrelated, department=turnen).exists()
    assert DepartmentProfile.objects.filter(person=unrelated, department=athletics).exists()
    assert AuditEntry.objects.filter(person_id=unrelated.pk, action="guest_fields_delete", actor__isnull=True).exists()
    assert DepartmentProfile.objects.filter(person=related, department=turnen).exists()
    assert DepartmentProfile.objects.filter(person=member_there, department=turnen).exists()


def test_person_kept_with_invitation_schedule_or_ended_membership(turnen):
    from datetime import time

    from portal.accounts.models import Invitation
    from portal.events.models import Schedule, ScheduleTrainer
    from portal.people.models import ClubMembership

    from .factories import function_of

    invited = guest(turnen, days_ago=100, first="Ines")
    Invitation.objects.create(person=invited, email="ines@example.org")
    fixed = guest(turnen, days_ago=100, first="Fritz")
    start = today() + timedelta(days=1)
    schedule = Schedule.objects.create(
        event=event_of(turnen),
        weekday=start.weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=start,
        valid_until=start + timedelta(weeks=2),
    )
    ScheduleTrainer.objects.create(schedule=schedule, person=fixed, function=function_of(turnen))
    former = guest(turnen, days_ago=100, first="Erna")
    ClubMembership.objects.create(
        person=former, joined_on=today() - timedelta(days=800), left_on=today() - timedelta(days=400)
    )

    assert guests.cleanup() == 0

    for person in (invited, fixed, former):
        assert Person.objects.filter(pk=person.pk).exists(), person
        assert not is_guest_role(person) and not GuestProfile.objects.filter(person=person).exists()


def test_two_guest_roles_only_one_expires(turnen, athletics):
    person = guest(turnen, days_ago=100)
    role(person, RoleKind.GUEST, athletics)  # frisch angelegt
    DepartmentProfile.objects.create(person=person, department=turnen, values={"x": 1})

    assert guests.cleanup() == 0

    assert not RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST, department=turnen).exists()
    assert RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST, department=athletics).exists()
    assert GuestProfile.objects.filter(person=person).exists()
    assert not DepartmentProfile.objects.filter(person=person, department=turnen).exists()


# Gast wird Mitglied (``guests.end_guest``, aus dem angenommenen Mitgliedsantrag)


def test_end_guest_removes_guest_roles_and_data(turnen, athletics):
    person = guest(turnen, days_ago=5)
    role(person, RoleKind.GUEST, athletics)
    profile_token = GuestProfile.objects.get(person=person).token
    head = user_of(member(first="Clara"))

    assert guests.end_guest(person, head) is True

    assert not is_guest_role(person)
    assert not GuestProfile.objects.filter(person=person).exists()
    assert guests.profile_for_token(profile_token) is None
    assert Participation.objects.filter(person=person).exists()  # Teilnahmen bleiben
    entries = AuditEntry.objects.filter(person_id=person.pk, actor=head)
    assert entries.filter(action="role_remove").count() == 2
    assert entries.filter(action="guest_data_delete", summary__contains="Mitglied").exists()
    # Kein Gast (mehr): nichts zu tun.
    assert guests.end_guest(person, head) is False
    assert AuditEntry.objects.filter(person_id=person.pk, action="guest_data_delete").count() == 1
