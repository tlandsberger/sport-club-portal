"""„Ich“ mit Familie auf „Termine“ (Spec 5.3): Leiste „Alle · <Name> …“, Zeilen und Meldungen mit Namen."""

import re

import pytest
from django.urls import reverse

from portal.events import agenda
from portal.events.agenda import AgendaFilter
from portal.events.models import ParticipationStatus
from portal.people.models import RoleKind

from .factories import client_of, event_of, member, occurrence, participation, represent, role, user_of

pytestmark = pytest.mark.django_db


def bar(text):
    """Einträge der Leiste „Person wählen“ (Text der Links) oder ``None`` ohne Leiste."""
    found = re.search(r'<nav[^>]*aria-label="Person wählen"[^>]*>(.*?)</nav>', text, re.S)
    if found is None:
        return None
    return [label.strip() for label in re.findall(r"<a [^>]*>([^<]*)</a>", found.group(1))]


def test_family_bar_only_with_representation(turnen):
    single = member(turnen, first="Lea")
    occurrence(event_of(turnen))
    text = client_of(user_of(single)).get(reverse("agenda")).text
    assert bar(text) is None
    assert agenda.agenda(user_of(member(turnen)), AgendaFilter()).family == []

    parent = member(turnen, first="Eva")
    represent(parent, member(turnen, first="Mia"))
    text = client_of(user_of(parent)).get(reverse("agenda")).text
    assert bar(text) == ["Alle", "Eva", "Mia"]


def test_family_bar_without_self(turnen, athletics):
    """Review Focus 3: Elternteil ohne Mitgliedschaft mit zwei Kindern – „Alle · Mia · Ben“ ohne eigene Person."""
    parent = member(club=False, first="Petra")
    mia, ben = member(turnen, first="Mia"), member(turnen, athletics, first="Ben")
    represent(parent, mia, ben)
    occurrence(event_of(turnen, title="Kinderturnen"))
    occurrence(event_of(turnen, title="Wettkampf"))
    user = user_of(parent)
    client = client_of(user)
    text = client.get(reverse("agenda")).text
    assert bar(text) == ["Alle", "Ben", "Mia"]  # Reihenfolge von ``visibility.own_persons``: Nachname, Vorname
    assert "Petra" not in bar(text)
    assert 'aria-current="page">Alle' in text.replace("\n", "")

    # Eingrenzen auf eine Person; die Ansicht und der Veranstalter-Filter bleiben erhalten.
    only_ben = occurrence(event_of(athletics, title="Nur Ben"))  # sieht nur Ben (Leichtathletik)
    result = agenda.agenda(user, AgendaFilter(person=mia.pk))
    assert all(row.person == mia for entry in result.entries for row in entry.rows)
    assert only_ben.pk not in [entry.occurrence.pk for entry in result.entries + result.more]
    text = client.get(reverse("agenda"), {"person": mia.pk, "ansicht": "alle", "veranstalter": str(turnen.pk)}).text
    assert "Nur Ben" not in text and "Kinderturnen" in text
    assert f'name="person" value="{mia.pk}"' in text  # Filterformular (Veranstaltung) behält die Person
    links = re.findall(r'href="([^"]*)"[^>]*aria-current="page"', text)
    assert any(f"person={mia.pk}" in link for link in links)
    assert any("ansicht=alle" in link and "veranstalter=" in link for link in links if f"person={mia.pk}" in link)

    # Fremde oder unbekannte Personen zeigen „Alle“, ohne Fehler und ohne Daten der Person.
    stranger = member(turnen, first="Zora")
    participation(occurrence(event_of(turnen, title="Anderer Termin")), stranger)
    for value in (str(stranger.pk), "999999", "abc"):
        response = client.get(reverse("agenda"), {"person": value})
        assert response.status_code == 200
        assert "Zora" not in response.text
        assert "Nur Ben" in response.text


def test_family_bar_includes_self_as_trainer_without_membership(turnen):
    """Wer selbst in den Listen auftaucht (hier als Übungsleiter ohne Mitgliedschaft), steht auch in der Leiste."""
    parent = member(club=False, first="Theo")
    role(parent, RoleKind.TRAINER, turnen)
    represent(parent, member(turnen, first="Mia"))
    occurrence(event_of(turnen))
    names = [person.first_name for person in agenda.agenda(user_of(parent), AgendaFilter()).family]
    assert names == ["Theo", "Mia"]


def test_rows_name_person(turnen):
    parent = member(turnen, first="Eva")
    mia = member(turnen, first="Mia")
    represent(parent, mia)
    occ = occurrence(event_of(turnen, title="Training"))
    user = user_of(parent)
    rows = agenda.agenda(user, AgendaFilter()).entries[0].rows
    assert [(row.name, row.named) for row in rows] == [("Eva", True), ("Mia", True)]
    text = client_of(user).get(reverse("agenda")).text
    assert re.search(r'<span class="text-sm">\s*Mia\s*</span>', text)
    assert ">Mia anmelden</button>" in text and ">Eva anmelden</button>" in text
    detail = client_of(user).get(reverse("occurrence_detail", args=[occ.pk])).text
    assert ">Mia anmelden</button>" in detail

    # Gleiche Vornamen in der Familie: Vor- und Nachname.
    twin = member(turnen, first="Mia")
    twin.last_name = "Anders"
    twin.save()
    represent(parent, twin)
    names = sorted(row.name for row in agenda.agenda(user, AgendaFilter()).entries[0].rows)
    assert names == ["Eva", "Mia Anders", "Mia Muster"]

    # Einzelperson: Knopf ohne Namen wie bisher.
    single = member(turnen, first="Lea")
    rows = agenda.agenda(user_of(single), AgendaFilter()).entries[0].rows
    assert not rows[0].named
    text = client_of(single.user).get(reverse("agenda")).text
    assert ">Anmelden</button>" in text and "Lea anmelden</button>" not in text


def test_messages_name_person(turnen):
    occ = occurrence(event_of(turnen))
    single = member(turnen, first="Lea")
    client = client_of(user_of(single))
    register = reverse("occurrence_register", args=[occ.pk, single.pk])
    unregister = reverse("occurrence_unregister", args=[occ.pk, single.pk])
    assert "Du bist angemeldet." in client.post(register, follow=True).text
    assert "Du bist abgemeldet." in client.post(unregister, follow=True).text

    parent = member(turnen, first="Eva")
    mia = member(turnen, first="Mia")
    represent(parent, mia)
    client = client_of(user_of(parent))
    text = client.post(reverse("occurrence_register", args=[occ.pk, mia.pk]), follow=True).text
    assert "Mia ist angemeldet." in text
    text = client.post(reverse("occurrence_unregister", args=[occ.pk, mia.pk]), follow=True).text
    assert "Mia ist abgemeldet." in text
    text = client.post(reverse("occurrence_register", args=[occ.pk, parent.pk]), follow=True).text
    assert "Eva ist angemeldet." in text

    # Warteliste
    full = event_of(turnen, title="Voll")
    full.capacity = 1
    full.save()
    taken = occurrence(full)
    participation(taken, member(turnen, first="Ole"), status=ParticipationStatus.REGISTERED)
    page = client.get(reverse("occurrence_register", args=[taken.pk, mia.pk])).text
    assert "Mia anmelden" in page
    text = client.post(reverse("occurrence_register", args=[taken.pk, mia.pk]), follow=True).text
    assert "Mia steht auf der Warteliste." in text


def test_family_order_matches_my_data(turnen):
    """Fix-Welle B M3: „Termine“ und „Meine Daten“ zeigen die Familie in derselben Reihenfolge (eigene Person, dann
    die vertretenen nach Nachname und Vorname)."""
    from portal.events import visibility

    parent = member(turnen, first="Eva")
    anna, bob = member(turnen, first="Anna"), member(turnen, first="Bob")
    anna.last_name = "Zeller"
    anna.save()
    bob.last_name = "Abel"
    bob.save()
    represent(parent, anna, bob)
    user = user_of(parent)
    assert [person.first_name for person in visibility.own_persons(user)] == ["Eva", "Bob", "Anna"]
    page = client_of(user).get(reverse("people:my_data"))
    assert [person.first_name for person in page.context["persons"]] == ["Eva", "Bob", "Anna"]


def test_single_person_sees_full_name_on_occurrence(turnen):
    """Fix-Welle B M4: Ohne Familie steht auf der Terminseite der ganze Name, nicht nur der Vorname."""
    single = member(turnen, first="Lea")
    occ = occurrence(event_of(turnen))
    user = user_of(single)
    rows = agenda.occurrence_rows(user, occ)
    assert [(row.name, row.named) for row in rows] == [("Lea Muster", False)]
    detail = client_of(user).get(reverse("occurrence_detail", args=[occ.pk])).text
    assert re.search(r'<div class="list-col-grow">\s*Lea Muster', detail)


def test_person_switch_drops_hidden_filters(turnen, athletics):
    """Fix-Welle B T5-1: Beim Wechsel der Person nimmt die Leiste den Filter „Veranstaltung“ nicht mit; ein
    Veranstalter-Filter, den die Auswahl der neuen Person nicht hat, gilt nicht (kein unsichtbarer Filter)."""
    parent = member(club=False, first="Petra")
    mia, ben = member(turnen, first="Mia"), member(athletics, first="Ben")
    represent(parent, mia, ben)
    run = event_of(athletics, title="Lauftraining")
    occurrence(run)
    occurrence(event_of(turnen, title="Kinderturnen"))
    client = client_of(user_of(parent))
    response = client.get(
        reverse("agenda"), {"person": ben.pk, "veranstalter": str(athletics.pk), "veranstaltung": run.pk}
    )
    links = dict((label, url) for label, url, _ in response.context["family_bar"])
    assert "veranstaltung=" not in links["Mia"] and "veranstaltung=" not in links["Alle"]
    switched = client.get(links["Mia"])
    assert "Kinderturnen" in switched.text
    assert switched.context["organizer"] == ""
    assert [entry.occurrence.event.title for entry in switched.context["agenda"].entries] == ["Kinderturnen"]
    # Kommt der Veranstalter in der Auswahl der Person vor, bleibt er.
    kept = client.get(reverse("agenda"), {"person": mia.pk, "veranstalter": str(turnen.pk)})
    assert kept.context["organizer"] == str(turnen.pk)


def test_family_bar_counts_future_membership(turnen):
    """Fix-Welle B T5-2: Wer erst künftig Mitglied wird (Eintritt in der Zukunft), sieht Termine ab dann und steht
    deshalb in der Leiste."""
    from datetime import timedelta

    from portal.people.models import DepartmentMembership

    from .factories import today

    parent = member(club=False, first="Eva")
    DepartmentMembership.objects.create(person=parent, department=turnen, joined_on=today() + timedelta(days=3))
    represent(parent, member(turnen, first="Mia"))
    occurrence(event_of(turnen), days=7)
    names = [person.first_name for person in agenda.agenda(user_of(parent), AgendaFilter()).family]
    assert names == ["Eva", "Mia"]


def test_agenda_query_count_with_family(turnen, athletics):
    """Fix-Welle B T5-3: Feste Zahl Abfragen für „Termine“ mit Familie und gewählter Person, unabhängig von der Zahl
    der Personen und Termine."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    parent = member(club=False, first="Petra")
    mia = member(turnen, first="Mia")
    represent(parent, mia, member(athletics, first="Ben"))
    occurrence(event_of(turnen, title="Kinderturnen"))
    user = user_of(parent)
    client = client_of(user)
    client.get(reverse("agenda"))  # Termine der Zeitpläne erzeugen, Sitzung anlegen

    def count() -> int:
        with CaptureQueriesContext(connection) as queries:
            response = client.get(reverse("agenda"), {"person": mia.pk, "veranstalter": str(turnen.pk)})
        assert response.status_code == 200 and response.context["person"] == mia
        return len(queries)

    small = count()
    for index in range(4):
        represent(parent, member(turnen, athletics, first=f"Kind{index}"))
        event = event_of(turnen, title=f"Kurs {index}")
        for days in (3, 5, 9):
            participation(occurrence(event, days=days), mia)
    large = count()
    assert large == small, (small, large)


def test_waitlist_message_for_single_person(turnen):
    """Fix-Welle B T5-4: Einzelperson auf der Warteliste: Meldung in Du-Form."""
    single = member(turnen, first="Lea")
    full = event_of(turnen, title="Voll")
    full.capacity = 1
    full.save()
    taken = occurrence(full)
    participation(taken, member(turnen, first="Ole"), status=ParticipationStatus.REGISTERED)
    client = client_of(user_of(single))
    text = client.post(reverse("occurrence_register", args=[taken.pk, single.pk]), follow=True).text
    assert "Du stehst auf der Warteliste." in text


def test_own_person_without_membership_shows_all(turnen):
    """Fix-Welle B T5-4: ``?person=`` mit der eigenen Person, die nicht in der Leiste steht (ohne Mitgliedschaft),
    zeigt „Alle“."""
    parent = member(club=False, first="Petra")
    represent(parent, member(turnen, first="Mia"), member(turnen, first="Ben"))
    occurrence(event_of(turnen, title="Kinderturnen"))
    response = client_of(user_of(parent)).get(reverse("agenda"), {"person": parent.pk})
    assert response.status_code == 200
    assert response.context["person"] is None
    assert 'aria-current="page">Alle' in response.text.replace("\n", "")
    assert "Kinderturnen" in response.text
