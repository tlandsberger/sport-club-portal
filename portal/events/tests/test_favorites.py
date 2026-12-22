"""Favoriten: je eigener Person und sichtbarer Veranstaltung, ohne Protokoll."""

from datetime import date

import pytest
from django.http import Http404
from django.test import Client
from django.urls import reverse

from portal.core.models import AuditEntry
from portal.events import agenda
from portal.events.agenda import AgendaFilter
from portal.events.models import EventFavorite
from portal.people.models import RoleKind

from .factories import event_of, group, member, occurrence, represent, role, user_of

pytestmark = pytest.mark.django_db


def client_of(user):
    client = Client()
    client.force_login(user)
    return client


def favorite_url(occurrence, person):
    return reverse("occurrence_favorite", args=[occurrence.pk, person.pk])


def test_set_favorite_on_and_off(turnen):
    person = member(turnen)
    event = event_of(turnen)
    occurrence(event)
    user = user_of(person)
    agenda.set_favorite(person, event, True, by=user)
    agenda.set_favorite(person, event, True, by=user)
    assert EventFavorite.objects.filter(person=person, event=event).count() == 1
    agenda.set_favorite(person, event, False, by=user)
    agenda.set_favorite(person, event, False, by=user)
    assert not EventFavorite.objects.exists()


def test_favorite_shows_in_mine_without_match(turnen):
    parent = member(club=False)
    child = member(turnen, first="Kim", birth=date(2015, 1, 1))
    represent(parent, child)
    event = event_of(turnen)
    group(event, min_age=99)
    own = occurrence(event)
    user = user_of(parent)
    assert agenda.agenda(user, AgendaFilter()).entries == []
    agenda.set_favorite(child, event, True, by=user)
    entries = agenda.agenda(user, AgendaFilter()).entries
    assert [entry.occurrence.pk for entry in entries] == [own.pk]
    row = entries[0].rows[0]
    assert row.person == child and row.favorite and row.relevant


def test_favorite_only_visible_events(turnen, athletics):
    person = member(turnen)
    other_event = event_of(athletics)
    other = occurrence(other_event)
    user = user_of(person)
    with pytest.raises(Http404):
        agenda.set_favorite(person, other_event, True, by=user)
    assert client_of(user).post(favorite_url(other, person), {"on": "1"}).status_code == 404
    assert not EventFavorite.objects.exists()


def test_favorite_only_own_persons(turnen):
    person = member(turnen)
    stranger = member(turnen, first="Fremd")
    event = event_of(turnen)
    own = occurrence(event)
    user = user_of(person)
    with pytest.raises(Http404):
        agenda.set_favorite(stranger, event, True, by=user)
    assert client_of(user).post(favorite_url(own, stranger), {"on": "1"}).status_code == 404
    assert not EventFavorite.objects.exists()


def test_invisible_favorite_has_no_effect(turnen):
    person = member(turnen)
    event = event_of(turnen)
    group(event, min_age=99)
    occurrence(event)
    EventFavorite.objects.create(person=person, event=event)
    user = user_of(person)
    assert len(agenda.agenda(user, AgendaFilter()).entries) == 1
    person.department_memberships.update(left_on="2020-06-01")
    person.club_membership.left_on = "2020-06-01"
    person.club_membership.save()
    result = agenda.agenda(user, AgendaFilter())
    assert result.entries == [] and result.more == []


def test_favorite_no_audit(turnen):
    person = member(turnen)
    event = event_of(turnen)
    own = occurrence(event)
    user = user_of(person)
    before = AuditEntry.objects.count()
    client = client_of(user)
    client.post(favorite_url(own, person), {"on": "1"})
    client.post(favorite_url(own, person), {"on": "0"})
    assert AuditEntry.objects.count() == before


def test_favorite_view_redirects_and_htmx_partial(turnen):
    person = member(turnen)
    event = event_of(turnen)
    own = occurrence(event)
    client = client_of(user_of(person))
    response = client.post(favorite_url(own, person), {"on": "1", "next": reverse("agenda")})
    assert response.status_code == 302 and response.url == reverse("agenda")
    assert EventFavorite.objects.filter(person=person, event=event).exists()
    response = client.post(favorite_url(own, person), {"on": "0", "next": "https://example.org/"})
    assert response.url == reverse("occurrence_detail", args=[own.pk])
    response = client.post(favorite_url(own, person), {"on": "1"}, headers={"HX-Request": "true"})
    assert response.status_code == 200
    assert "<html" not in response.text and "Favorit" in response.text
    assert client.get(favorite_url(own, person)).status_code == 405


def test_favorite_star_on_occurrence_page(turnen):
    person = member(turnen)
    own = occurrence(event_of(turnen))
    text = client_of(user_of(person)).get(reverse("occurrence_detail", args=[own.pk])).text
    assert favorite_url(own, person) in text


# Fix-Runde 1: Favorit nur, wenn die Person selbst den Termin sieht


def test_trainer_without_membership_gets_star(turnen):
    trainer = member(club=False)
    role(trainer, RoleKind.TRAINER, turnen)
    event = event_of(turnen)
    own = occurrence(event)
    client = client_of(user_of(trainer))
    assert favorite_url(own, trainer) in client.get(reverse("occurrence_detail", args=[own.pk])).text
    client.post(favorite_url(own, trainer), {"on": "1"})
    assert EventFavorite.objects.filter(person=trainer, event=event).exists()
    entries = agenda.agenda(trainer.user, AgendaFilter()).entries
    assert [entry.occurrence.pk for entry in entries] == [own.pk]


def test_no_favorite_for_child_outside_its_department(turnen, athletics):
    """Elternteil ist Übungsleiter in Turnen, das Kind nur Mitglied in Leichtathletik."""
    parent = member(club=False)
    role(parent, RoleKind.TRAINER, turnen)
    child = member(athletics, first="Kim")
    represent(parent, child)
    event = event_of(turnen)
    own = occurrence(event)
    user = user_of(parent)
    with pytest.raises(Http404):
        agenda.set_favorite(child, event, True, by=user)
    client = client_of(user)
    assert client.post(favorite_url(own, child), {"on": "1"}).status_code == 404
    text = client.get(reverse("occurrence_detail", args=[own.pk])).text
    assert favorite_url(own, parent) in text and favorite_url(own, child) not in text
    assert [row.person for row in agenda.occurrence_rows(user, own)] == [parent]
    agenda.set_favorite(parent, event, True, by=user)
    assert not EventFavorite.objects.filter(person=child).exists()


def test_favorite_of_person_without_sight_has_no_row(turnen, athletics):
    parent = member(club=False)
    role(parent, RoleKind.TRAINER, turnen)
    child = member(athletics, first="Kim")
    represent(parent, child)
    event = event_of(turnen)
    occurrence(event)
    EventFavorite.objects.create(person=child, event=event)  # z. B. aus der Zeit vor einem Wechsel
    result = agenda.agenda(user_of(parent), AgendaFilter())
    assert result.entries == []
    assert [row.person for row in result.more[0].rows] == [parent]
