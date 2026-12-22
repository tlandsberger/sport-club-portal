"""Seite „Termine“: ein Eintrag je Termin, Zeilen je eigener Person, Filter, Startseite, Menü."""

import re
from datetime import date, timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.events import agenda
from portal.events.agenda import AgendaFilter
from portal.events.models import EventFavorite
from portal.events.targeting import Match
from portal.people.models import RoleKind

from .factories import event_of, group, member, occurrence, represent, role, today, user_of

pytestmark = pytest.mark.django_db


def client_of(user):
    client = Client()
    client.force_login(user)
    return client


def titles(text):
    """Titel der Termin-Einträge auf der Seite."""
    return re.findall(r'<a class="link link-hover font-semibold" href="/termine/\d+/">([^<]*)</a>', text)


def pks(entries):
    return [entry.occurrence.pk for entry in entries]


def born(age):
    return date(today().year - age, 3, 1)


def test_agenda_one_entry_per_occurrence_rows_per_person(turnen):
    """Review Focus 4: Vertreter mit zwei Kindern, eines passt."""
    parent = member(club=False)
    fits = member(turnen, first="Kim", birth=born(8))
    too_old = member(turnen, first="Ben", birth=born(15))
    represent(parent, fits, too_old)
    event = event_of(turnen, title="Kinderturnen")
    group(event, min_age=6, max_age=10)
    own = occurrence(event)
    result = agenda.agenda(user_of(parent), AgendaFilter())
    assert pks(result.entries) == [own.pk]
    rows = {row.person.first_name: row for row in result.entries[0].rows}
    assert set(rows) == {"Kim", "Ben"}  # der Vertreter selbst ist kein Mitglied
    assert rows["Kim"].match == Match.YES and rows["Kim"].relevant
    assert rows["Ben"].match == Match.NO and not rows["Ben"].relevant
    text = client_of(parent.user).get(reverse("agenda")).text
    assert titles(text) == ["Kinderturnen"]
    assert "Kim Muster" in text and "Ben Muster" in text and "passt nicht" in text


def test_agenda_not_matching_goes_to_more(turnen):
    person = member(turnen, birth=born(30))
    event = event_of(turnen, title="Kinderturnen")
    group(event, max_age=10)
    kids = occurrence(event)
    fitting = occurrence(event_of(turnen, title="Erwachsene"))
    result = agenda.agenda(user_of(person), AgendaFilter())
    assert pks(result.entries) == [fitting.pk]
    assert pks(result.more) == [kids.pk]
    text = client_of(person.user).get(reverse("agenda")).text
    assert "Weitere Termine" in text


def test_agenda_shows_maybe(turnen):
    person = member(turnen)  # ohne Geburtsdatum
    event = event_of(turnen)
    group(event, max_age=10)
    own = occurrence(event)
    result = agenda.agenda(user_of(person), AgendaFilter())
    assert pks(result.entries) == [own.pk]
    assert result.entries[0].rows[0].match == Match.MAYBE


def test_agenda_only_upcoming_and_sorted(turnen):
    person = member(turnen)
    event = event_of(turnen)
    later = occurrence(event, days=9)
    sooner = occurrence(event, days=2)
    occurrence(event, days=-2)
    assert pks(agenda.agenda(user_of(person), AgendaFilter()).entries) == [sooner.pk, later.pk]


def test_trainer_extra_occurrences_are_more(turnen):
    trainer = member(club=False)
    role(trainer, RoleKind.TRAINER, turnen)
    own = occurrence(event_of(turnen))
    result = agenda.agenda(user_of(trainer), AgendaFilter())
    assert result.entries == []
    assert pks(result.more) == [own.pk]


def test_agenda_filters_mine_favorites_department(turnen):
    person = member(turnen, birth=born(30))
    kids_event = event_of(turnen, title="Kinder")
    group(kids_event, max_age=10)
    kids = occurrence(kids_event)
    adults = occurrence(event_of(turnen, title="Erwachsene"), days=8)
    club = occurrence(event_of(None, title="Fest"), days=9)
    favorite_event = event_of(turnen, title="Favorit")
    group(favorite_event, max_age=10)
    favorite = occurrence(favorite_event, days=10)
    EventFavorite.objects.create(person=person, event=favorite_event)
    user = user_of(person)

    mine = agenda.agenda(user, AgendaFilter())
    assert pks(mine.entries) == [adults.pk, club.pk, favorite.pk]
    assert pks(mine.more) == [kids.pk]

    everything = agenda.agenda(user, AgendaFilter(mine=False))
    assert pks(everything.entries) == [kids.pk, adults.pk, club.pk, favorite.pk]
    assert everything.more == []

    favorites = agenda.agenda(user, AgendaFilter(favorites=True))
    assert pks(favorites.entries) == [favorite.pk]
    assert favorites.more == []

    department = agenda.agenda(user, AgendaFilter(department=turnen.pk))
    assert pks(department.entries) == [adults.pk, favorite.pk]
    assert pks(department.more) == [kids.pk]
    assert pks(agenda.agenda(user, AgendaFilter(department=agenda.CLUB)).entries) == [club.pk]

    event = agenda.agenda(user, AgendaFilter(event=kids_event.pk))
    assert event.entries == [] and pks(event.more) == [kids.pk]


def test_agenda_filter_ignores_invisible_event(turnen, athletics):
    person = member(turnen)
    occurrence(event_of(turnen))
    other = event_of(athletics)
    occurrence(other)
    result = agenda.agenda(user_of(person), AgendaFilter(event=other.pk))
    assert result.entries == [] and result.more == []


def test_agenda_view_filters(turnen):
    person = member(turnen, birth=born(30))
    occurrence(event_of(turnen, title="Erwachsene"))
    club_event = event_of(None, title="Fest")
    occurrence(club_event)
    client = client_of(user_of(person))
    assert titles(client.get(reverse("agenda")).text) == ["Erwachsene", "Fest"]
    assert titles(client.get(reverse("agenda"), {"veranstalter": "verein"}).text) == ["Fest"]
    assert titles(client.get(reverse("agenda"), {"ansicht": "favoriten"}).text) == []
    assert titles(client.get(reverse("agenda"), {"veranstaltung": club_event.pk}).text) == ["Fest"]
    assert client.get(reverse("agenda"), {"veranstaltung": "x", "veranstalter": "?"}).status_code == 200


def test_department_filter_only_with_two_organizers(turnen):
    person = member(turnen)
    occurrence(event_of(turnen))
    user = user_of(person)
    assert len(agenda.agenda(user, AgendaFilter()).organizers) == 1
    assert 'name="veranstalter"' not in client_of(user).get(reverse("agenda")).text
    occurrence(event_of(None))
    assert agenda.agenda(user, AgendaFilter()).organizers == [None, turnen]
    assert 'name="veranstalter"' in client_of(user).get(reverse("agenda")).text


def _queries(user):
    with CaptureQueriesContext(connection) as captured:
        result = agenda.agenda(user, AgendaFilter())
        [row.match for entry in result.entries + result.more for row in entry.rows]
    return len(captured.captured_queries)


def test_agenda_query_count(turnen, athletics):
    """30 Termine × 3 Personen brauchen nicht mehr Abfragen als je einer."""
    parent = member(turnen)
    kids = [member(turnen, first="Kim", birth=born(8)), member(athletics, first="Ben", birth=born(12))]
    represent(parent, *kids)
    user = user_of(parent)
    turnen_event, athletics_event, club_event = event_of(turnen), event_of(athletics), event_of(None)
    group(turnen_event, max_age=10)
    EventFavorite.objects.create(person=kids[0], event=club_event)
    for event in (turnen_event, athletics_event, club_event):
        occurrence(event)
    _queries(user)  # Person des Benutzers geladen
    few = _queries(user)
    for days in range(2, 11):
        for event in (turnen_event, athletics_event, club_event):
            occurrence(event, days=days)
    assert _queries(user) == few


def test_next_entries_on_home(turnen):
    person = member(turnen)
    event = event_of(turnen, title="Turnstunde")
    for days in range(1, 6):
        occurrence(event, days=days)
    user = user_of(person)
    entries = agenda.next_entries(user)
    assert len(entries) == 3
    assert entries[0].occurrence.starts_at.date() <= (today() + timedelta(days=1))
    text = client_of(user).get(reverse("home")).text
    assert "Nächste Termine" in text and titles(text) == ["Turnstunde"] * 3
    assert reverse("agenda") in text


def test_home_without_entries_has_no_section(turnen):
    user = user_of(member(turnen))
    assert "Nächste Termine" not in client_of(user).get(reverse("home")).text


def test_home_query_count_bounded(turnen, django_assert_max_num_queries):
    person = member(turnen)
    event = event_of(turnen)
    for days in range(1, 31):
        occurrence(event, days=days)
    client = client_of(user_of(person))
    client.get(reverse("home"))
    with CaptureQueriesContext(connection) as captured:
        client.get(reverse("home"))
    for days in range(31, 61):
        occurrence(event, days=days)
    with django_assert_max_num_queries(len(captured.captured_queries)):
        client.get(reverse("home"))


def test_menu_item_for_persons(client_for):
    text = client_for("parent").get(reverse("home")).text
    assert f'href="{reverse("agenda")}"' in text
    response = client_for("parent").get(reverse("agenda"))
    assert response.status_code == 200 and "Termine" in response.text


def test_agenda_requires_login(client, db):
    assert client.get(reverse("agenda")).status_code == 302


# Fix-Runde 1


def test_entries_cut_at_limit_are_marked(turnen, monkeypatch):
    person = member(turnen)
    event = event_of(turnen)
    for days in range(1, 4):
        occurrence(event, days=days)
    user = user_of(person)
    monkeypatch.setattr(agenda, "ENTRY_LIMIT", 3)
    assert not agenda.agenda(user, AgendaFilter()).truncated
    occurrence(event, days=4)
    result = agenda.agenda(user, AgendaFilter())
    assert len(result.entries) == 3 and result.truncated
    everything = agenda.agenda(user, AgendaFilter(mine=False))
    assert len(everything.entries) == 3 and everything.truncated


def test_more_cut_at_limit_is_marked(turnen, monkeypatch):
    person = member(turnen, birth=born(30))
    event = event_of(turnen)
    group(event, max_age=10)
    for days in range(1, 3):
        occurrence(event, days=days)
    user = user_of(person)
    monkeypatch.setattr(agenda, "MORE_LIMIT", 2)
    assert not agenda.agenda(user, AgendaFilter()).truncated
    occurrence(event, days=3)
    result = agenda.agenda(user, AgendaFilter())
    assert len(result.more) == 2 and result.truncated


def test_organizer_filter_only_verein_or_department(turnen):
    person = member(turnen)
    occurrence(event_of(turnen, title="Erwachsene"))
    occurrence(event_of(None, title="Fest"))
    client = client_of(user_of(person))
    text = client.get(reverse("agenda")).text
    assert ">Veranstalter</span>" in text and ">Abteilung</span>" not in text
    assert titles(client.get(reverse("agenda"), {"veranstalter": "0"}).text) == ["Erwachsene", "Fest"]
    assert titles(client.get(reverse("agenda"), {"veranstalter": str(turnen.pk)}).text) == ["Erwachsene"]


def test_next_entries_loads_no_filter_data(turnen, monkeypatch):
    person = member(turnen)
    occurrence(event_of(turnen))
    user = user_of(person)

    def fail(*args, **kwargs):
        raise AssertionError("Filterdaten geladen")

    monkeypatch.setattr(agenda, "_organizers", fail)
    assert len(agenda.next_entries(user)) == 1


def test_trainer_row_without_membership(turnen):
    trainer = member(club=False)
    role(trainer, RoleKind.TRAINER, turnen)
    own = occurrence(event_of(turnen))
    result = agenda.agenda(user_of(trainer), AgendaFilter())
    assert [row.person for row in result.more[0].rows] == [trainer]
    assert result.more[0].rows[0].match == Match.NO
    assert pks(result.more) == [own.pk]
