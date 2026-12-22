"""Sichtbarkeit der Termine (Spec Abschnitt 5) und die Termin-Seite."""

from datetime import time, timedelta

import pytest
from django.test import Client
from django.urls import reverse

from portal.events import visibility
from portal.events.models import Occurrence
from portal.people.models import RoleKind

from .factories import event_of, member, occurrence, represent, role, today, user_of

pytestmark = pytest.mark.django_db


def seen(user):
    return set(visibility.visible_occurrences(user).values_list("pk", flat=True))


def client_of(user):
    client = Client()
    client.force_login(user)
    return client


def test_own_persons_are_self_and_represented(turnen):
    parent = member()
    first, second = member(turnen, first="Kim"), member(turnen, first="Ben")
    represent(parent, first, second)
    user = user_of(parent)
    assert visibility.own_persons(user) == [parent, second, first]  # selbst zuerst, dann nach Namen


def test_member_sees_own_department_only(turnen, athletics):
    own = occurrence(event_of(turnen))
    club = occurrence(event_of(None))
    other = occurrence(event_of(athletics))
    user = user_of(member(turnen))
    assert seen(user) == {own.pk, club.pk}
    assert other.pk not in seen(user)


def test_club_event_needs_club_membership(turnen):
    club = occurrence(event_of(None))
    user = user_of(member(turnen, club=False))
    assert club.pk not in seen(user)


def test_left_member_day_boundary(turnen):
    last_day = today() + timedelta(days=10)
    user = user_of(member(turnen, left=last_day))
    on_last_day = occurrence(event_of(turnen), day=last_day, at=time(23, 30))
    day_after = occurrence(event_of(turnen), day=last_day + timedelta(days=1), at=time(0, 30))
    club_on_last_day = occurrence(event_of(None), day=last_day)
    club_day_after = occurrence(event_of(None), day=last_day + timedelta(days=1))
    assert seen(user) == {on_last_day.pk, club_on_last_day.pk}
    assert day_after.pk not in seen(user) and club_day_after.pk not in seen(user)


def test_member_before_joining_does_not_see(turnen):
    person = member(turnen)
    person.department_memberships.update(joined_on=today() + timedelta(days=10))
    before = occurrence(event_of(turnen), days=9)
    after = occurrence(event_of(turnen), days=10)
    assert seen(user_of(person)) == {after.pk}
    assert before.pk not in seen(person.user)


def test_representative_sees_child_department(turnen, athletics):
    parent = member(club=False)
    child = member(turnen, first="Kim")
    represent(parent, child)
    own = occurrence(event_of(turnen))
    club = occurrence(event_of(None))
    other = occurrence(event_of(athletics))
    user = user_of(parent)
    assert seen(user) == {own.pk, club.pk}
    assert other.pk not in seen(user)


def test_trainer_sees_all_of_organizer(turnen, athletics):
    trainer = member(club=False)
    role(trainer, RoleKind.TRAINER, turnen)
    own = occurrence(event_of(turnen))
    other = occurrence(event_of(athletics))
    user = user_of(trainer)
    assert own.pk in seen(user)
    assert other.pk not in seen(user)


def test_club_event_visible_to_all_trainers(turnen, athletics):
    club = occurrence(event_of(None))
    department_trainer = member(club=False)
    role(department_trainer, RoleKind.TRAINER, athletics)
    club_trainer = member(club=False, first="Ben")
    role(club_trainer, RoleKind.TRAINER)
    assert seen(user_of(department_trainer)) == {club.pk}
    assert seen(user_of(club_trainer)) == {club.pk}
    athletics.is_active = False
    athletics.save()
    assert seen(user_of(member(club=False, first="Ida"))) == set()
    assert club.pk not in seen(department_trainer.user)


def test_participation_keeps_visible(turnen):
    """Bedingung 3: Eine Teilnahme (jeder Status) hält den Termin sichtbar, auch nach dem Austritt."""
    from portal.events.models import ParticipationStatus

    from .factories import participation

    yesterday = today() - timedelta(days=1)
    person = member(turnen, left=yesterday)
    kept = occurrence(event_of(turnen))
    waiting = occurrence(event_of(turnen))
    other = occurrence(event_of(turnen))
    user = user_of(person)
    assert seen(user) == set()
    participation(kept, person)
    participation(waiting, person, status=ParticipationStatus.WAITLIST)
    participation(other, person, status=ParticipationStatus.CANCELLED)  # abgemeldet zählt nicht (R15)
    assert seen(user) == {kept.pk, waiting.pk}
    assert other.pk not in seen(user)
    assert set(visibility.person_occurrences(person).values_list("pk", flat=True)) == {kept.pk, waiting.pk}


def test_managers_see_their_departments(turnen, athletics):
    own = occurrence(event_of(turnen))
    other = occurrence(event_of(athletics))
    club = occurrence(event_of(None))
    head = member(club=False)
    role(head, RoleKind.DEPARTMENT_HEAD, turnen)
    admin = member(club=False, first="Ada")
    role(admin, RoleKind.DEPARTMENT_ADMIN, turnen)
    assert seen(user_of(head)) == {own.pk}
    assert seen(user_of(admin)) == {own.pk}
    club_head = member(club=False, first="Clara")
    role(club_head, RoleKind.CLUB_HEAD)
    assert seen(user_of(club_head)) == {own.pk, other.pk, club.pk}


def test_inactive_department_only_for_club_managers(turnen):
    past = occurrence(event_of(turnen), days=-30)
    upcoming = occurrence(event_of(turnen))
    plain = member(turnen)
    trainer = member(turnen, first="Theo")
    role(trainer, RoleKind.TRAINER, turnen)
    head = member(turnen, first="Tom")
    role(head, RoleKind.DEPARTMENT_HEAD, turnen)
    club_admin = member(first="Ada")
    role(club_admin, RoleKind.CLUB_ADMIN)
    users = [user_of(person) for person in (plain, trainer, head)]
    turnen.is_active = False
    turnen.save()
    for user in users:
        assert seen(user) == set()
    assert seen(user_of(club_admin)) == {past.pk, upcoming.pk}
    response = client_of(club_admin.user).get(reverse("occurrence_detail", args=[past.pk]))
    assert response.status_code == 200
    assert reverse("occurrence_edit", args=[past.pk]) not in response.text
    assert client_of(users[2]).get(reverse("occurrence_detail", args=[past.pk])).status_code == 404


def test_inactive_department_event_read_only_for_club_managers(turnen):
    event = event_of(turnen)
    occurrence(event, days=-30)
    club_admin = member(first="Ada")
    role(club_admin, RoleKind.CLUB_ADMIN)
    client = client_of(user_of(club_admin))
    turnen.is_active = False
    turnen.save()
    response = client.get(reverse("event_detail", args=[event.pk]))
    assert response.status_code == 200
    assert reverse("event_edit", args=[event.pk]) not in response.text
    assert client.get(reverse("event_edit", args=[event.pk])).status_code == 404


def test_inactive_user_sees_nothing(turnen):
    occurrence(event_of(turnen))
    user = user_of(member(turnen))
    user.is_active = False
    user.save()
    assert seen(user) == set()


def test_visible_occurrences_is_one_query(turnen, django_assert_num_queries):
    occurrence(event_of(turnen))
    person = member(turnen)
    represent(person, member(turnen, first="Kim"))
    user = user_of(person)
    queryset = visibility.visible_occurrences(user)
    with django_assert_num_queries(1):
        list(queryset)


def test_can_view_occurrence(turnen, athletics):
    own = occurrence(event_of(turnen))
    other = occurrence(event_of(athletics))
    user = user_of(member(turnen))
    assert visibility.can_view_occurrence(user, own)
    assert not visibility.can_view_occurrence(user, other)


def test_visible_events(turnen, athletics):
    own = event_of(turnen)
    occurrence(own)
    occurrence(own, days=8)
    occurrence(event_of(athletics))
    event_of(turnen, title="Ohne Termine")
    user = user_of(member(turnen))
    assert list(visibility.visible_events(user)) == [own]


# Termin-Seite


def test_outside_view_is_404(turnen, athletics):
    other = occurrence(event_of(athletics))
    own = occurrence(event_of(turnen, title="Turnstunde"))
    client = client_of(user_of(member(turnen)))
    assert client.get(reverse("occurrence_detail", args=[other.pk])).status_code == 404
    response = client.get(reverse("occurrence_detail", args=[own.pk]))
    assert response.status_code == 200
    assert "Turnstunde" in response.text
    assert reverse("occurrence_edit", args=[own.pk]) not in response.text


def test_occurrence_detail_shows_management_for_managers(turnen):
    own = occurrence(event_of(turnen))
    head = member(club=False)
    role(head, RoleKind.DEPARTMENT_HEAD, turnen)
    response = client_of(user_of(head)).get(reverse("occurrence_detail", args=[own.pk]))
    assert response.status_code == 200
    assert reverse("occurrence_edit", args=[own.pk]) in response.text
    assert reverse("occurrence_cancel", args=[own.pk]) in response.text
    assert reverse("event_detail", args=[own.event_id]) in response.text


def test_occurrence_detail_shows_match_per_person(turnen):
    event = event_of(turnen)
    own = occurrence(event)
    parent = member(club=False)
    represent(parent, member(turnen, first="Kim"))
    response = client_of(user_of(parent)).get(reverse("occurrence_detail", args=[own.pk]))
    assert "Kim Muster" in response.text and "passt" in response.text


def test_event_rows_link_to_occurrence_page(turnen):
    own = occurrence(event_of(turnen))
    head = member(club=False)
    role(head, RoleKind.DEPARTMENT_HEAD, turnen)
    response = client_of(user_of(head)).get(reverse("event_detail", args=[own.event_id]))
    assert reverse("occurrence_detail", args=[own.pk]) in response.text


# Fix-Runde 1: Sicht je Person


def test_person_q_and_person_sees_agree(turnen, athletics):
    from portal.events.targeting import MatchContext

    left = today() + timedelta(days=7)
    persons = [
        member(turnen),
        member(athletics, first="Lea", left=left),
        member(club=False, first="Theo"),
        member(club=False, first="Clara"),
    ]
    role(persons[2], RoleKind.TRAINER, turnen)
    role(persons[3], RoleKind.TRAINER)
    for event in (event_of(turnen), event_of(athletics), event_of(None)):
        occurrence(event)
    occurrence(event_of(athletics), days=8)  # nach dem Austritt von Lea
    occurrence(event_of(None), days=8)
    occurrences = list(Occurrence.objects.select_related("event__department"))
    ctx = MatchContext.build(persons, occurrences)
    trainers = visibility.trainer_scopes(persons)
    for person in persons:
        expected = set(visibility.person_occurrences(person).values_list("pk", flat=True))
        found = {item.pk for item in occurrences if visibility.person_sees(item, person, ctx, trainers, set())}
        assert found == expected, person
    assert visibility.person_occurrences(persons[2]).count() == 3  # Turnen und zweimal Verein
    assert visibility.person_occurrences(persons[1]).count() == 2  # Leichtathletik und Verein bis zum Austritt
