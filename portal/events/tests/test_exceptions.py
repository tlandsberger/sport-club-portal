"""Ausnahmen: Leitung und Übungsleiter des Termins tragen aktive Mitglieder ein (Spec 6.6)."""

from datetime import date, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from portal.core.models import Area, AuditEntry
from portal.events import registration
from portal.events.models import Participation, ParticipationStatus
from portal.events.registration import RegistrationError
from portal.people.models import Person

from .factories import event_of, function_of, group, member, occurrence, participation, today

pytestmark = pytest.mark.django_db


def named(last, *departments, first="Max", **kwargs):
    person = member(*departments, first=first, **kwargs)
    person.last_name = last
    person.save()
    return person


def test_exception_candidates_rules(turnen, athletics, users, client_for):
    occ = occurrence(event_of(turnen), days=10)
    day = today() + timedelta(days=10)
    head = users["turnen_head"]
    active = named("Sonnenschein", turnen)
    named("Sonnenberg", athletics)  # andere Abteilung
    named("Sonnenfeld", turnen, left=day - timedelta(days=1))  # am Termintag ausgetreten
    last_day = named("Sonnental", turnen, left=day)  # Austrittstag = Termintag zählt noch
    registered = named("Sonnenhof", turnen)
    participation(occ, registered)
    cancelled = named("Sonnenweg", turnen)
    participation(occ, cancelled, status=ParticipationStatus.CANCELLED)
    assert registration.exception_candidates(occ, "So", head) == []
    found = registration.exception_candidates(occ, "sonne", head)
    assert {person.pk for person in found} == {active.pk, last_day.pk, cancelled.pk}
    assert registration.exception_candidates(occ, "max sonnens", head) == [active]
    for number in range(12):
        named(f"Regen{number:02d}", turnen)
    assert len(registration.exception_candidates(occ, "regen", head)) == 10
    club_occ = occurrence(event_of(None))
    club_only = named("Sonnenkind")
    no_club = named("Sonnenlos", turnen, club=False)
    club_found = {person.pk for person in registration.exception_candidates(club_occ, "sonnen", users["club_head"])}
    assert club_only.pk in club_found and no_club.pk not in club_found
    with pytest.raises(PermissionDenied):
        registration.exception_candidates(occ, "sonne", users["athletics_member"])
    # Suche per htmx: nur Name und Jahrgang.
    active.birth_date = date(2012, 3, 4)
    active.email = "sonne@example.org"
    active.phone = "0123 456"
    active.save()
    response = client_for("turnen_head").get(
        reverse("occurrence_participant_add", args=[occ.pk]), {"suche": "sonnensch"}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 200
    assert "Sonnenschein" in response.text and "2012" in response.text
    assert "04.03.2012" not in response.text and "sonne@example.org" not in response.text
    assert "0123 456" not in response.text
    assert "<html" not in response.text
    short = client_for("turnen_head").get(
        reverse("occurrence_participant_add", args=[occ.pk]), {"suche": "so"}, HTTP_HX_REQUEST="true"
    )
    assert "Sonnenschein" not in short.text and "mindestens 3 Zeichen" in short.text


def test_exception_register_outside_rules(turnen, users, client_for):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    group(event, max_age=5)
    occ = occurrence(event)
    occ.registration_closes_at = timezone.now() - timedelta(hours=1)
    occ.save()
    participation(occ, member(turnen, first="Erste"))
    person = named("Sonnenschein", turnen, birth=date(2000, 1, 1))
    response = client_for("turnen_head").post(
        reverse("occurrence_participant_add", args=[occ.pk]) + f"?person={person.pk}", {}
    )
    assert response.status_code == 302
    found = Participation.objects.get(occurrence=occ, person=person)
    assert found.status == ParticipationStatus.REGISTERED  # über die Höchstzahl, nach Schluss, außerhalb
    assert found.exception_by == users["turnen_head"] and found.off_target


def test_exception_only_active_members(turnen, athletics, users):
    occ = occurrence(event_of(turnen))
    foreign = named("Fremd", athletics)
    with pytest.raises(RegistrationError, match="aktive Mitglieder"):
        registration.register(occ, foreign, users["turnen_head"], answers={}, exception=True)


def test_exception_needs_lead(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    person = named("Sonnenschein", turnen)
    url = reverse("occurrence_participant_add", args=[occ.pk])
    assert client_for("trainer").get(url).status_code == 403  # sieht den Termin, leitet ihn nicht
    assert client_for("athletics_member").get(url).status_code == 404
    with pytest.raises(PermissionDenied):
        registration.register(occ, person, users["trainer"], answers={}, exception=True)
    participation(occ, users["trainer"].person, function=function_of(turnen))
    assert client_for("trainer").get(url).status_code == 200
    registration.register(occ, person, users["trainer"], answers={}, exception=True)
    assert Participation.objects.filter(person=person).exists()


def test_exception_form_shows_person_and_questions(turnen, users, client_for):
    from portal.events.models import EventQuestion

    event = event_of(turnen)
    EventQuestion.objects.create(event=event, label="Notfallnummer", required=True)
    occ = occurrence(event)
    person = named("Sonnenschein", turnen)
    stranger = named("Fremd", club=False)
    url = reverse("occurrence_participant_add", args=[occ.pk])
    page = client_for("turnen_head").get(url, {"person": person.pk})
    assert "Sonnenschein" in page.text and "Notfallnummer" in page.text
    assert client_for("turnen_head").get(url, {"person": stranger.pk}).status_code == 404


def test_audit_on_exception_and_forced_unregister(turnen, users):
    occ = occurrence(event_of(turnen))
    person = named("Sonnenschein", turnen)
    head = users["turnen_head"]
    found = registration.register(occ, person, head, answers={}, exception=True)
    entry = AuditEntry.objects.get(area=Area.EVENTS, person_id=person.pk, action="participation_exception")
    assert entry.actor == head and "Ausnahme" in entry.summary
    registration.unregister(found, head, force=True)
    entry = AuditEntry.objects.get(area=Area.EVENTS, person_id=person.pk, action="participation_force_unregister")
    assert entry.actor == head
    assert Person.objects.filter(pk=person.pk).exists()
