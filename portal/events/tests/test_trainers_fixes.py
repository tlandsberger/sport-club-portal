"""Fix-Runde 1 zu Task 6: feste Übungsleiter beim Ändern und Anlegen, „eingerichtet“, Löschen, Haken."""

from datetime import time, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from portal.accounts.tests.factories import make_user
from portal.events import hooks, schedules, services, trainers
from portal.events.models import Event, Participation, ParticipationStatus, Schedule, ScheduleTrainer
from portal.people.models import RoleKind

from .factories import event_of, function_of, member, occurrence, participation, role, today, trainer

pytestmark = pytest.mark.django_db


def capture(name):
    calls = []
    hooks.connect(name, lambda **kwargs: calls.append(kwargs))
    return calls


def active_row(occ, person):
    return Participation.objects.filter(occurrence=occ, person=person).exclude(status="cancelled").first()


def weekly(**kwargs):
    return {
        "weekdays": [today().weekday()],
        "start_time": time(18),
        "end_time": time(19),
        "valid_from": today() + timedelta(days=1),
        "valid_until": today() + timedelta(weeks=3),
        "repeat": "weeks",
        "interval": 1,
        "week_of_month": None,
        **kwargs,
    }


def test_changing_function_does_not_reassign_handed_over(turnen, users):
    event = event_of(turnen)
    function, other = function_of(turnen), function_of(turnen, name="Betreuer")
    schedule = Schedule.objects.create(
        event=event,
        weekday=today().weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=today() + timedelta(days=1),
        valid_until=today() + timedelta(weeks=3),
    )
    theo, head = users["trainer"].person, users["turnen_head"]
    trainers.save_schedule_trainer(schedule, theo, function, by=head)
    schedules.generate(schedule)
    first, *rest = list(schedule.occurrences.order_by("starts_at"))
    ole = trainer(turnen, first="Ole").person
    trainers.hand_over(active_row(first, theo), ole, by=head)
    trainers.save_schedule_trainer(schedule, theo, other, by=head)
    assert active_row(first, theo) is None  # nicht wieder eingetragen
    assert active_row(first, ole).function == function
    assert all(active_row(occ, theo).function == other for occ in rest)


def test_mail_code_user_may_take_function(turnen):
    person = member(turnen, first="Mira")
    role(person, RoleKind.TRAINER, turnen)
    user = make_user("mira@example.org", person=person, password=None)
    function, event = function_of(turnen), event_of(turnen)
    assert not trainers.can_take_function(person, function, event)  # noch nie angemeldet
    user.last_login = timezone.now()
    user.save()
    assert trainers.can_take_function(person, function, event)
    assert person in trainers.eligible_trainers(event)
    assert person not in trainers.trainers_without_access(turnen)


def test_event_with_fixed_trainer_deletable(turnen, users):
    function = function_of(turnen)
    function.is_billable = True
    function.save()
    event = services.create_event(
        {"department": turnen, "title": "Training"},
        dates_mode="weekly",
        once=None,
        weekly=weekly(),
        by=users["turnen_head"],
        fixed_trainers=[(users["trainer"].person, function)],
    )
    assert Participation.objects.filter(occurrence__event=event).exists()
    assert not services.has_registrations(event)
    services.delete_event(event, users["turnen_head"])
    assert not Event.objects.filter(pk=event.pk).exists()
    # mit bestätigten Stunden nicht
    other = event_of(turnen, title="Gestern")
    past = occurrence(other, days=-1)
    row = participation(past, users["trainer"].person, function=function)
    trainers.confirm(row, 60, by=users["trainer"])
    with pytest.raises(ValidationError):
        services.delete_event(other, users["turnen_head"])


def test_create_event_with_fixed_trainers(turnen, users):
    function = function_of(turnen)
    theo, head = users["trainer"].person, users["turnen_head"]
    event = services.create_event(
        {"department": turnen, "title": "Wöchentlich"},
        dates_mode="weekly",
        once=None,
        weekly=weekly(),
        by=head,
        fixed_trainers=[(theo, function)],
    )
    schedule = event.schedules.get()
    assert ScheduleTrainer.objects.get(schedule=schedule).person == theo
    assert all(active_row(occ, theo).function == function for occ in event.occurrences.all())
    single = services.create_event(
        {"department": turnen, "title": "Einmalig"},
        dates_mode="once",
        once={"date": today() + timedelta(days=5), "start_time": time(10), "end_time": time(11)},
        weekly=None,
        by=head,
        fixed_trainers=[(theo, function)],
    )
    assert active_row(single.occurrences.get(), theo).function == function
    # unzulässig: nichts gespeichert
    outsider = member(turnen, first="Mo")
    before = Event.objects.count()
    with pytest.raises(ValidationError):
        services.create_event(
            {"department": turnen, "title": "Ungültig"},
            dates_mode="weekly",
            once=None,
            weekly=weekly(),
            by=head,
            fixed_trainers=[(outsider, function)],
        )
    assert Event.objects.count() == before and not Schedule.objects.filter(event__title="Ungültig").exists()


def test_create_event_form_with_fixed_trainers(turnen, users, client_for):
    function = function_of(turnen)
    client = client_for("turnen_head")
    url = reverse("event_create", args=[turnen.pk])
    assert "Fest eingeteilte Übungsleiter" in client.get(url).text
    day = today() + timedelta(days=7)
    data = {
        "title": "Kurs",
        "target_mode": "required",
        "dates_mode": "once",
        "date": day.isoformat(),
        "start_time": "18:00",
        "end_time": "19:00",
        "repeat": "weeks",
        "interval": "1",
        "trainer_1": users["trainer"].person.pk,
        "trainer_function_1": function.pk,
    }
    response = client.post(url, data)
    assert response.status_code == 302
    event = Event.objects.get(title="Kurs")
    assert active_row(event.occurrences.get(), users["trainer"].person).function == function
    incomplete = client.post(url, {**data, "title": "Halb", "trainer_function_1": ""})
    assert incomplete.status_code == 200 and not Event.objects.filter(title="Halb").exists()
    later = client.post(url, {**data, "title": "Später", "dates_mode": "later"})
    assert later.status_code == 200 and not Event.objects.filter(title="Später").exists()


def test_function_changed_hook(turnen, users, django_capture_on_commit_callbacks):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    changed = capture("function_changed")
    theo, ole, head = users["trainer"], trainer(turnen, first="Ole"), users["turnen_head"]
    with django_capture_on_commit_callbacks(execute=True):
        own = trainers.set_function(occ, theo.person, function, by=theo)
    assert changed == []  # selbst eingetragen
    with django_capture_on_commit_callbacks(execute=True):
        row = trainers.set_function(occ, ole.person, function, by=head)
        assert changed == []  # erst nach dem Commit
    assert changed[-1] == {"participation": row, "by": head, "action": "assigned"}
    with django_capture_on_commit_callbacks(execute=True):
        trainers.withdraw(row, by=theo)  # anderer Übungsleiter mit Funktion leitet den Termin
    assert changed[-1]["action"] == "removed" and changed[-1]["participation"].person == ole.person
    count = len(changed)
    with django_capture_on_commit_callbacks(execute=True):
        trainers.hand_over(own, ole.person, by=theo)  # dafür gibt es handed_over
        trainers.withdraw(active_row(occ, ole.person), by=ole)  # selbst ausgetragen
    assert len(changed) == count
    assert active_row(occ, ole.person) is None
    assert Participation.objects.filter(occurrence=occ, status=ParticipationStatus.CANCELLED).count() == 2


def test_create_event_invalid_second_pair_saves_nothing(turnen, users, django_capture_on_commit_callbacks):
    function = function_of(turnen)
    changed = capture("function_changed")
    before = Event.objects.count()
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(ValidationError):
        services.create_event(
            {"department": turnen, "title": "Ungültig"},
            dates_mode="once",
            once={"date": today() + timedelta(days=5), "start_time": time(10), "end_time": time(11)},
            weekly=None,
            by=users["turnen_head"],
            fixed_trainers=[(users["trainer"].person, function), (member(turnen, first="Mo"), function)],
        )
    assert Event.objects.count() == before and not Participation.objects.exists()
    assert changed == []


def test_fixed_trainer_rows_only_with_one_organizer(turnen, users, client_for):
    function_of(turnen)
    function_of(None)
    trainer(None, first="Vera")
    hint = "Fest eingeteilte Übungsleiter trägst du nach dem Anlegen am Zeitplan bzw. Termin ein."
    single = client_for("turnen_head").get(reverse("event_create", args=[turnen.pk])).text
    assert 'name="trainer_1"' in single and hint not in single
    several = client_for("club_head").get(reverse("event_create", args=["verein"])).text
    assert 'name="trainer_1"' not in several and hint in several
