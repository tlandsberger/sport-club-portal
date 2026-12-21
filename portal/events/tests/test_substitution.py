"""Vertretungen: Übertragen, Vertreten, Austragen und „Übungsleiter fehlt“ (Spec 6.7)."""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from portal.events import hooks, trainers
from portal.events.models import Participation, ParticipationStatus
from portal.events.trainers import TrainerError

from .factories import client_of, event_of, function_of, member, occurrence, trainer

pytestmark = pytest.mark.django_db


def capture(name):
    calls = []
    hooks.connect(name, lambda **kwargs: calls.append(kwargs))
    return calls


def billable(department, name="Trainer"):
    function = function_of(department, name=name)
    function.is_billable = True
    function.save()
    return function


def active_row(occ, person):
    return Participation.objects.filter(occurrence=occ, person=person).exclude(status="cancelled").first()


def test_hand_over_substitute_withdraw_rights(turnen, users, client_for, django_capture_on_commit_callbacks):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    theo, ole, ina = users["trainer"], trainer(turnen, first="Ole"), trainer(turnen, first="Ina")
    handed = capture("handed_over")
    with django_capture_on_commit_callbacks(execute=True):
        row = trainers.set_function(occ, theo.person, function, by=theo)
    # andere Übungsleiter dürfen nicht übertragen oder austragen, nur vertreten
    with pytest.raises(PermissionDenied), django_capture_on_commit_callbacks(execute=True):
        trainers.hand_over(row, ina.person, by=ole)
    with pytest.raises(PermissionDenied), django_capture_on_commit_callbacks(execute=True):
        trainers.withdraw(row, by=ole)
    with pytest.raises(TrainerError), django_capture_on_commit_callbacks(execute=True):
        trainers.substitute(row, theo.person, by=theo)  # eigene Zeile
    with pytest.raises(PermissionDenied), django_capture_on_commit_callbacks(execute=True):
        trainers.substitute(row, ina.person, by=ole)  # nur sich selbst
    with pytest.raises(TrainerError), django_capture_on_commit_callbacks(execute=True):
        trainers.substitute(row, users["parent"].person, by=users["parent"])  # kein Übungsleiter
    with django_capture_on_commit_callbacks(execute=True):
        taken = trainers.substitute(row, ole.person, by=ole)
    assert taken.person == ole.person and taken.function == function
    row.refresh_from_db()
    assert row.status == ParticipationStatus.CANCELLED
    assert handed[-1]["previous_person"] == theo.person and handed[-1]["participation"] == taken
    # eigene Zeile übertragen
    with pytest.raises(TrainerError), django_capture_on_commit_callbacks(execute=True):
        trainers.hand_over(taken, member(turnen, first="Mo"), by=ole)  # darf die Funktion nicht übernehmen
    with django_capture_on_commit_callbacks(execute=True):
        given = trainers.hand_over(taken, ina.person, by=ole)
    assert given.person == ina.person and len(handed) == 2
    # Leitung überträgt und trägt aus
    with django_capture_on_commit_callbacks(execute=True):
        back = trainers.hand_over(given, theo.person, by=users["turnen_head"])
    with django_capture_on_commit_callbacks(execute=True):
        trainers.withdraw(back, by=users["turnen_head"])
    assert not Participation.objects.filter(occurrence=occ, function__isnull=False).exclude(status="cancelled")
    # Ansichten
    with django_capture_on_commit_callbacks(execute=True):
        row = trainers.set_function(occ, theo.person, function, by=theo)
    hand_over_url = reverse("trainer_hand_over", args=[occ.pk, row.pk])
    assert client_of(ole).get(hand_over_url).status_code == 403
    assert client_for("trainer").get(hand_over_url).status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        response = client_for("trainer").post(hand_over_url, {"person": ina.person.pk})
    assert response.status_code == 302 and active_row(occ, ina.person).function == function
    row = active_row(occ, ina.person)
    substitute_url = reverse("trainer_substitute", args=[occ.pk, row.pk])
    assert client_of(ole).post(substitute_url).status_code == 302
    assert active_row(occ, ole.person).function == function
    row = active_row(occ, ole.person)
    withdraw_url = reverse("trainer_withdraw", args=[occ.pk, row.pk])
    assert client_of(ina).post(withdraw_url).status_code == 403
    assert client_of(ole).get(withdraw_url).status_code == 200
    assert client_of(ole).post(withdraw_url).status_code == 302
    assert active_row(occ, ole.person) is None
    assert client_for("athletics_member").get(withdraw_url).status_code == 404


def test_participant_switched_by_hand_over(turnen, users):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    function = function_of(turnen)
    ole = trainer(turnen, first="Ole")
    Participation.objects.create(occurrence=occ, person=ole.person)  # als Teilnehmer angemeldet
    waiting = member(turnen, first="Wim")
    Participation.objects.create(occurrence=occ, person=waiting, status=ParticipationStatus.WAITLIST)
    row = trainers.set_function(occ, users["trainer"].person, function, by=users["trainer"])
    given = trainers.hand_over(row, ole.person, by=users["trainer"])
    assert given.function == function and Participation.objects.filter(occurrence=occ, person=ole.person).count() == 1
    assert active_row(occ, waiting).status == ParticipationStatus.REGISTERED


def test_last_billable_withdraw_marks_missing_and_notifies(
    turnen, users, client_for, django_capture_on_commit_callbacks
):
    occ = occurrence(event_of(turnen))
    function = billable(turnen)
    helper = function_of(turnen, name="Helfer")
    theo, ole = users["trainer"], trainer(turnen, first="Ole")
    missing = capture("trainer_missing")
    with django_capture_on_commit_callbacks(execute=True):
        row = trainers.set_function(occ, theo.person, function, by=theo)
    with django_capture_on_commit_callbacks(execute=True):
        trainers.set_function(occ, ole.person, helper, by=ole)
    assert trainers.leaves_without_billable(row)
    url = reverse("trainer_withdraw", args=[occ.pk, row.pk])
    assert "letzte" in client_for("trainer").get(url).text
    with django_capture_on_commit_callbacks(execute=True):
        trainers.withdraw(row, by=theo)
    occ.refresh_from_db()
    assert occ.trainer_missing_since is not None
    assert len(missing) == 1 and missing[0]["occurrence"] == occ and missing[0]["by"] == theo
    # wieder eingetragen: nicht mehr fehlend
    with django_capture_on_commit_callbacks(execute=True):
        row = trainers.set_function(occ, theo.person, function, by=theo)
    occ.refresh_from_db()
    assert occ.trainer_missing_since is None
    # zwei abrechnungsrelevante: kein Fehlen
    second = trainer(turnen, first="Ina")
    with django_capture_on_commit_callbacks(execute=True):
        trainers.set_function(occ, second.person, function, by=second)
    assert not trainers.leaves_without_billable(row)
    with django_capture_on_commit_callbacks(execute=True):
        trainers.withdraw(row, by=theo)
    occ.refresh_from_db()
    assert occ.trainer_missing_since is None and len(missing) == 1
    # nach Beginn: keine Nachricht
    past = occurrence(event_of(turnen), days=-1)
    with django_capture_on_commit_callbacks(execute=True):
        late = trainers.set_function(past, theo.person, function, by=users["turnen_head"])
    assert not trainers.leaves_without_billable(late)
    with django_capture_on_commit_callbacks(execute=True):
        trainers.withdraw(late, by=users["turnen_head"])
    past.refresh_from_db()
    assert past.trainer_missing_since is None and len(missing) == 1


def test_withdraw_refused_for_confirmed_hours(turnen, users):
    past = occurrence(event_of(turnen), days=-1)
    function = billable(turnen)
    row = trainers.set_function(past, users["trainer"].person, function, by=users["turnen_head"])
    trainers.confirm(row, 60, by=users["trainer"])
    with pytest.raises(TrainerError):
        trainers.withdraw(row, by=users["turnen_head"])
    with pytest.raises(TrainerError):
        trainers.hand_over(row, trainer(turnen, first="Ole").person, by=users["turnen_head"])


def test_remove_function_only_for_leaders(turnen, users):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    ole = trainer(turnen, first="Ole")
    row = trainers.set_function(occ, ole.person, function, by=ole)
    with pytest.raises(PermissionDenied):
        trainers.remove_function(row, by=trainer(turnen, first="Ina"))  # ohne Funktion am Termin
    trainers.remove_function(row, by=users["turnen_head"])
    assert active_row(occ, ole.person) is None


def test_hand_over_to_participant_frees_place_when_trainers_count(turnen, users):
    event = event_of(turnen)
    event.capacity = 2
    event.trainers_count = True
    event.save()
    occ = occurrence(event)
    function = function_of(turnen)
    row = trainers.set_function(occ, users["trainer"].person, function, by=users["trainer"])
    ole = trainer(turnen, first="Ole")
    Participation.objects.create(occurrence=occ, person=ole.person)
    waiting = member(turnen, first="Wim")
    Participation.objects.create(occurrence=occ, person=waiting, status=ParticipationStatus.WAITLIST)
    trainers.hand_over(row, ole.person, by=users["trainer"])
    assert active_row(occ, waiting).status == ParticipationStatus.REGISTERED
