"""Teilnehmerliste: wer sie sieht und was darin steht (Spec 6.6)."""

from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.events import participants
from portal.events.models import EventQuestion, ParticipationStatus
from portal.people.models import DepartmentProfile, FieldDefinition, FieldOption, FieldType, RoleKind

from .factories import event_of, function_of, member, occurrence, participation, represent, role, user_of

pytestmark = pytest.mark.django_db


def url(occ):
    return reverse("occurrence_participants", args=[occ.pk])


def test_participants_visibility_window(turnen, athletics, users, client_for):
    event = event_of(turnen)
    past = occurrence(event, days=-14)
    older = occurrence(event, days=-15)
    trainer = users["trainer"]
    function = function_of(turnen)
    participation(past, trainer.person, function=function)
    participation(older, trainer.person, function=function)
    assert client_for("trainer").get(url(past)).status_code == 200
    assert client_for("trainer").get(url(older)).status_code == 403
    upcoming = occurrence(event)
    assert client_for("trainer").get(url(upcoming)).status_code == 403  # ohne Funktion am Termin
    participation(upcoming, trainer.person, function=function)
    assert client_for("trainer").get(url(upcoming)).status_code == 200
    now = timezone.now()
    assert participants.can_see_participants(trainer, upcoming, now=now)
    assert not participants.can_see_participants(trainer, upcoming, now=upcoming.ends_at + timedelta(days=16))
    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        assert client_for(name).get(url(older)).status_code == 200, name
    member_user = user_of(member(turnen, first="Mira"))
    from .factories import client_of

    assert client_of(member_user).get(url(upcoming)).status_code == 403
    assert client_for("athletics_member").get(url(upcoming)).status_code == 404


def test_participants_cancelled_function_does_not_count(turnen, users):
    occ = occurrence(event_of(turnen))
    participation(occ, users["trainer"].person, function=function_of(turnen), status=ParticipationStatus.CANCELLED)
    assert not participants.can_see_participants(users["trainer"], occ)


def test_participants_emergency_contact(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    child = member(turnen, first="Kim", birth=date(2015, 5, 1))
    child.phone = "0111 222"
    child.save()
    mother = member(first="Maria")
    mother.phone = "0333 444"
    mother.save()
    father = member(first="Paul")
    father.email = "paul@example.org"
    father.save()
    represent(mother, child)
    represent(father, child)
    participation(occ, child)
    found = participants.participants(occ)
    assert len(found) == 1
    entry = found[0]
    assert entry.name == "Kim Muster" and entry.birth_year == 2015
    assert entry.phone == "0111 222"
    assert entry.contacts == [("Maria Muster", "0333 444"), ("Paul Muster", "paul@example.org")]
    text = client_for("turnen_head").get(url(occ)).text
    assert "0111 222" in text and "0333 444" in text and "paul@example.org" in text
    assert "05.2015" not in text  # nur der Jahrgang


def test_participants_contents(turnen, users, client_for):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.CHOICE)
    FieldOption.objects.create(field=level, label="Anfänger", position=1)
    note_field = FieldDefinition.objects.create(department=turnen, label="Allergien", type=FieldType.TEXT)
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    size = EventQuestion.objects.create(event=event, label="Größe")
    occ = occurrence(event)
    first = member(turnen, first="Ada")
    DepartmentProfile.objects.create(
        person=first, department=turnen, values={level.key: level.options.get().pk, note_field.key: "Nüsse"}
    )
    participation(occ, first, answers={f"q{size.pk}": "M"}, note="Komme später", off_target=True)
    waiting = member(turnen, first="Ben")
    participation(occ, waiting, status=ParticipationStatus.WAITLIST)
    gone = member(turnen, first="Cem")
    participation(occ, gone, status=ParticipationStatus.CANCELLED)
    trainer = users["trainer"].person
    participation(occ, trainer, function=function_of(turnen, name="Trainer"))
    found = participants.participants(occ)
    assert [entry.name for entry in found] == ["Theo Muster", "Ada Muster", "Ben Muster"]
    assert found[0].function == "Trainer"
    assert found[1].status == "angemeldet" and found[2].status == "Warteliste"
    assert found[1].answers == [("Größe", "M")]
    assert found[1].fields == [("Stufe", "Anfänger")]  # nur Kriterien-Felder, kein Textfeld
    assert found[1].note == "Komme später" and found[1].off_target
    text = client_for("turnen_head").get(url(occ)).text
    assert "Komme später" in text and "Warteliste" in text and "Anfänger" in text
    assert "Cem" not in text
    assert "außerhalb der Zielgruppe" in text


def test_participants_query_count(turnen, django_assert_max_num_queries):
    occ = occurrence(event_of(turnen))
    for number in range(3):
        participation(occ, member(turnen, first=f"P{number}"))
    with django_assert_max_num_queries(8):
        participants.participants(occ)
    parent = member(first="Eltern")
    for number in range(10):
        child = member(turnen, first=f"K{number}")
        represent(parent, child)
        participation(occ, child)
    with django_assert_max_num_queries(8):
        participants.participants(occ)


def test_occurrence_page_links_participants(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    assert url(occ) in client_for("turnen_head").get(reverse("occurrence_detail", args=[occ.pk])).text
    assert url(occ) not in client_for("trainer").get(reverse("occurrence_detail", args=[occ.pk])).text


def test_trainer_role_needed_only_as_function(turnen, athletics, users):
    """Die Funktion am Termin zählt; ein Übungsleiter anderer Abteilungen sieht nichts."""
    occ = occurrence(event_of(turnen))
    other = member(athletics, first="Olaf")
    role(other, RoleKind.TRAINER, athletics)
    assert not participants.can_see_participants(user_of(other), occ)
