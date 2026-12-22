"""Übungsleiter: Funktionen übernehmen, einteilen, feste Übungsleiter eines Zeitplans, Tagesplan (Spec 6.3, 6.6)."""

from datetime import time, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from portal.core.models import AuditEntry
from portal.events import schedules, services, trainers
from portal.events.models import (
    EventType,
    Occurrence,
    Participation,
    ParticipationStatus,
    Schedule,
    ScheduleTrainer,
)
from portal.events.trainers import TrainerError
from portal.people.models import RoleKind

from .factories import (
    client_of,
    event_of,
    function_of,
    member,
    occurrence,
    participation,
    role,
    today,
    trainer,
)

pytestmark = pytest.mark.django_db


def make_schedule(event, **values):
    return Schedule.objects.create(
        event=event,
        weekday=today().weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=today(),
        **values,
    )


def active_row(occ, person):
    return Participation.objects.filter(occurrence=occ, person=person).exclude(status="cancelled").first()


# Wer eine Funktion übernehmen darf


def test_can_take_function_rules(turnen, athletics):
    function = function_of(turnen)
    event_a, event_b = event_of(turnen), event_of(athletics)
    theo = trainer(turnen).person
    assert trainers.can_take_function(theo, function, event_a)
    assert trainers.function_unavailable(theo, function, event_a) is None
    assert not trainers.can_take_function(theo, function_of(athletics), event_b)
    club_function = function_of(None)
    assert trainers.can_take_function(theo, club_function, event_of(None))
    # ohne Benutzer
    without_user = member(turnen, first="Udo")
    role(without_user, RoleKind.TRAINER, turnen)
    assert not trainers.can_take_function(without_user, function, event_a)
    assert "Zugang" in trainers.function_unavailable(without_user, function, event_a)
    # deaktivierter Benutzer
    deactivated = trainer(turnen, first="Dana")
    deactivated.is_active = False
    deactivated.save()
    assert not trainers.can_take_function(deactivated.person, function, event_a)
    # ohne eingerichtete Anmeldung
    assert not trainers.can_take_function(trainer(turnen, first="Nele", password=False).person, function, event_a)
    # Funktion anderer Art
    kind_a = EventType.objects.create(department=turnen, name="Kurs")
    kind_b = EventType.objects.create(department=turnen, name="Wettkampf")
    event_a.event_type = kind_a
    event_a.save()
    function.event_types.set([kind_b])
    assert not trainers.can_take_function(theo, function, event_a)
    function.event_types.set([kind_a, kind_b])
    assert trainers.can_take_function(theo, function, event_a)
    # Funktion eines anderen Veranstalters
    assert not trainers.can_take_function(theo, club_function, event_a)
    # deaktivierte Funktion
    function.is_active = False
    function.save()
    assert not trainers.can_take_function(theo, function, event_a)


def test_no_functions_hint(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    url = reverse("occurrence_detail", args=[occ.pk])
    functions_url = reverse("event_functions", args=[str(turnen.pk)])
    admin_text = client_for("turnen_admin").get(url).text
    assert "Übungsleiter" in admin_text and functions_url in admin_text
    head_text = client_for("turnen_head").get(url).text
    assert "Wende dich an die Administration" in head_text and functions_url not in head_text
    function_of(turnen)
    assert functions_url not in client_for("turnen_admin").get(url).text


def test_set_function_switches_registration_and_promotes(turnen, users):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    function = function_of(turnen)
    theo = users["trainer"].person
    participation(occ, theo)
    waiting = member(turnen, first="Wim")
    participation(occ, waiting, status=ParticipationStatus.WAITLIST)
    row = trainers.set_function(occ, theo, function, by=users["turnen_head"])
    assert row.function == function and row.status == ParticipationStatus.REGISTERED
    assert Participation.objects.filter(occurrence=occ, function__isnull=False).count() == 1
    assert active_row(occ, waiting).status == ParticipationStatus.REGISTERED  # Platz frei, nachgerückt
    with pytest.raises(TrainerError):
        trainers.set_function(occ, theo, function, by=users["turnen_head"])  # schon eingetragen


def test_set_function_rights(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    other = trainer(turnen, first="Ole")
    # selbst eintragen
    trainers.set_function(occ, users["trainer"].person, function, by=users["trainer"])
    # andere eintragen nur, wer den Termin leitet
    with pytest.raises(PermissionDenied):
        trainers.set_function(occ, users["trainer"].person, function, by=other)
    third = trainer(turnen, first="Tim")
    trainers.set_function(occ, third.person, function, by=users["trainer"])  # Übungsleiter mit Funktion leitet
    with pytest.raises(TrainerError):
        trainers.set_function(occ, member(turnen, first="Mo"), function, by=users["turnen_head"])
    # Ansicht
    url = reverse("occurrence_trainers", args=[occ.pk])
    response = client_of(other).post(url, {"person": other.person.pk, "function": function.pk})
    assert response.status_code == 302 and active_row(occ, other.person).function == function
    assert client_for("athletics_member").post(url, {"person": 1, "function": function.pk}).status_code == 404
    outsider = trainer(turnen, first="Ina")
    response = client_of(outsider).post(url, {"person": users["turnen_head"].person.pk, "function": function.pk})
    assert response.status_code == 403
    # nach dem Ende trägt sich niemand mehr selbst ein
    past = occurrence(event_of(turnen), days=-1)
    with pytest.raises(TrainerError):
        trainers.set_function(past, other.person, function, by=other)
    trainers.set_function(past, other.person, function, by=users["turnen_head"])


def test_function_usage_counts_schedule_trainers(turnen, users):
    function = function_of(turnen)
    schedule = make_schedule(event_of(turnen))
    assert services.function_usage(function) == 0
    ScheduleTrainer.objects.create(schedule=schedule, person=users["trainer"].person, function=function)
    assert services.function_usage(function) == 1
    unused = function_of(turnen, name="Betreuer")
    usage = services.function_usage_map(type(function).objects.filter(department=turnen))
    assert usage == {function.pk: 1, unused.pk: 0}


# Feste Übungsleiter eines Zeitplans


def test_schedule_trainer_applied_to_new_occurrences_and_future_on_change(turnen, users):
    event = event_of(turnen)
    function, other_function = function_of(turnen), function_of(turnen, name="Betreuer")
    schedule = make_schedule(event, valid_until=today() + timedelta(weeks=4))
    theo = users["trainer"].person
    head = users["turnen_head"]
    trainers.save_schedule_trainer(schedule, theo, function, by=head)
    schedules.generate(schedule)
    future = list(schedule.occurrences.filter(starts_at__gt=services.timezone.now()))
    assert future
    for occ in future:
        assert active_row(occ, theo).function == function
    # vergangener Termin mit bestätigten Stunden bleibt
    past_start = schedules.local_datetime(today() - timedelta(days=7), time(18))
    past = Occurrence.objects.create(
        event=event, schedule=schedule, starts_at=past_start, ends_at=past_start + timedelta(hours=1)
    )
    done = participation(past, theo, function=function, minutes=60, confirmed_at=past_start)
    # gesperrter künftiger Termin bleibt
    locked = future[0]
    locked_row = active_row(locked, theo)
    trainers.register_lock(lambda row: "gesperrt" if row.occurrence_id == locked.pk else None)
    trainers.save_schedule_trainer(schedule, theo, other_function, by=head)
    assert ScheduleTrainer.objects.get(schedule=schedule, person=theo).function == other_function
    for occ in future[1:]:
        assert active_row(occ, theo).function == other_function
    locked_row.refresh_from_db()
    assert locked_row.function == function
    done.refresh_from_db()
    assert done.function == function and done.minutes == 60
    # weiterer fester Übungsleiter
    ole = trainer(turnen, first="Ole")
    trainers.save_schedule_trainer(schedule, ole.person, function, by=head)
    assert all(active_row(occ, ole.person) for occ in future[1:])
    assert active_row(locked, ole.person) is None
    # nicht einteilbar
    with pytest.raises(TrainerError):
        trainers.save_schedule_trainer(schedule, member(turnen, first="Mo"), function, by=head)
    # entfernen: künftige Einteilungen fallen weg
    entry = ScheduleTrainer.objects.get(schedule=schedule, person=ole.person)
    trainers.remove_schedule_trainer(entry, by=head)
    assert all(active_row(occ, ole.person) is None for occ in future[1:])


def test_schedule_trainer_occurrences_stay_regenerable(turnen, users):
    event = event_of(turnen)
    function = function_of(turnen)
    schedule = make_schedule(event, valid_until=today() + timedelta(weeks=3))
    theo = users["trainer"].person
    trainers.save_schedule_trainer(schedule, theo, function, by=users["turnen_head"])
    schedules.generate(schedule)
    occ = schedule.occurrences.filter(starts_at__gt=services.timezone.now()).first()
    assert not schedules.is_touched(occ)  # nur die festen Übungsleiter
    before = services.schedule_snapshot(schedule)
    schedule.start_time, schedule.end_time = time(17), time(18)
    services.save_schedule(schedule, before, by=users["turnen_head"])
    renewed = schedule.occurrences.filter(starts_at__gt=services.timezone.now()).first()
    assert renewed.starts_at.astimezone(services.timezone.get_default_timezone()).hour == 17
    assert active_row(renewed, theo).function == function
    # Übertragen, Austragen oder bestätigte Stunden machen den Termin berührt
    ole = trainer(turnen, first="Ole").person
    trainers.hand_over(active_row(renewed, theo), ole, by=users["turnen_head"])
    assert schedules.is_touched(renewed)
    confirmed = occurrence(event, days=-3)
    participation(
        confirmed, theo, function=function, status=ParticipationStatus.CANCELLED, confirmed_at=confirmed.starts_at
    )
    assert schedules.is_touched(confirmed)


def test_schedule_trainers_view(turnen, users, client_for):
    event = event_of(turnen)
    function = function_of(turnen)
    schedule = make_schedule(event, valid_until=today() + timedelta(weeks=2))
    url = reverse("schedule_trainers", args=[event.pk, schedule.pk])
    head = client_for("turnen_head")
    page = head.get(url)
    assert page.status_code == 200 and "Theo" in page.text
    assert head.post(url, {"person": users["trainer"].person.pk, "function": function.pk}).status_code == 302
    entry = ScheduleTrainer.objects.get(schedule=schedule)
    assert head.post(url, {"remove": entry.pk}).status_code == 302
    assert not ScheduleTrainer.objects.exists()
    assert client_for("trainer").get(url).status_code == 404
    assert client_for("athletics_member").get(url).status_code == 404


# Termine anlegen


def test_can_add_occurrence(turnen, athletics, users, client_for):
    event = event_of(turnen)
    function = function_of(turnen)
    theo = users["trainer"]
    assert trainers.can_add_occurrence(users["turnen_head"], event)
    assert not trainers.can_add_occurrence(theo, event)
    schedule = make_schedule(event, valid_until=today() + timedelta(weeks=2))
    ScheduleTrainer.objects.create(schedule=schedule, person=theo.person, function=function)
    assert trainers.can_add_occurrence(theo, event)
    assert not trainers.can_add_occurrence(theo, event, today=today() + timedelta(weeks=3))  # Zeitplan beendet
    assert not trainers.can_add_occurrence(theo, event_of(turnen, title="Andere"))
    assert not trainers.can_add_occurrence(users["parent"], event)
    url = reverse("occurrence_create", args=[event.pk])
    assert client_for("trainer").get(url).status_code == 200
    day = today() + timedelta(days=3)
    values = {"date": day.isoformat(), "start_time": "10:00", "end_time": "11:00"}
    response = client_for("trainer").post(url, values)
    added = Occurrence.objects.get(event=event, schedule__isnull=True)
    assert response.status_code == 302 and response.url == reverse("occurrence_detail", args=[added.pk])
    assert client_of(trainer(turnen, first="Ole")).get(url).status_code == 403
    assert client_for("athletics_member").get(url).status_code == 404


def test_trainer_with_function_leads_occurrence(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    edit = reverse("occurrence_edit", args=[occ.pk])
    assert client_for("trainer").get(edit).status_code == 403
    participation(occ, users["trainer"].person, function=function)
    assert client_for("trainer").get(edit).status_code == 200
    response = client_for("trainer").post(reverse("occurrence_cancel", args=[occ.pk]), {"reason": "Halle zu"})
    assert response.url == reverse("occurrence_detail", args=[occ.pk])
    occ.refresh_from_db()
    assert occ.is_cancelled


# Markierung, Tagesplan, Protokoll


def test_deactivated_user_marked_for_leaders(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    ole = trainer(turnen, first="Ole")
    trainers.set_function(occ, ole.person, function, by=users["turnen_head"])
    ole.is_active = False
    ole.save()
    section = trainers.section(users["turnen_head"], occ)
    assert [row.no_access for row in section.rows] == [True]
    url = reverse("occurrence_detail", args=[occ.pk])
    assert "ohne Zugang" in client_for("turnen_head").get(url).text
    theo_text = client_for("trainer").get(url).text
    assert "Ole" in theo_text and "ohne Zugang" not in theo_text


def test_functions_page_names_trainers_without_access(turnen, users, client_for):
    without_user = member(turnen, first="Udo")
    role(without_user, RoleKind.TRAINER, turnen)
    trainer(turnen, first="Nele", password=False)
    assert {person.first_name for person in trainers.trainers_without_access(turnen)} == {"Udo", "Nele"}
    text = client_for("turnen_admin").get(reverse("event_functions", args=[str(turnen.pk)])).text
    assert "Udo Muster" in text and "Nele Muster" in text and "Theo Muster" not in text


def test_day_plan_only_own_organizers(turnen, athletics, users, client_for):
    day = today() + timedelta(days=2)
    own = occurrence(event_of(turnen, title="Turnstunde"), day=day)
    club = occurrence(event_of(None, title="Vereinsfest"), day=day, at=time(10))
    occurrence(event_of(athletics, title="Lauftreff"), day=day)
    occurrence(event_of(turnen, title="Morgen"), day=day + timedelta(days=1))
    assert trainers.day_plan(users["trainer"], day) == [club, own]
    assert trainers.day_plan(users["parent"], day) == []
    url = reverse("day_plan")
    response = client_for("trainer").get(f"{url}?tag={day.isoformat()}")
    assert response.status_code == 200
    assert "Turnstunde" in response.text and "Vereinsfest" in response.text and "Lauftreff" not in response.text
    assert f"tag={(day + timedelta(days=1)).isoformat()}" in response.text
    assert f"tag={(day - timedelta(days=1)).isoformat()}" in response.text
    assert client_for("trainer").get(f"{url}?tag=kaputt").status_code == 200
    assert client_for("parent").get(url).status_code == 403


def test_menu_for_trainers(users, client_for):
    text = client_for("trainer").get(reverse("home")).text
    assert reverse("my_claims") in text and reverse("day_plan") in text
    other = client_for("athletics_member").get(reverse("home")).text
    assert reverse("day_plan") not in other


def test_audit_on_all_changes(turnen, users):
    head = users["turnen_head"]
    theo = users["trainer"]
    function = function_of(turnen)
    function.is_billable = True
    function.save()
    ole = trainer(turnen, first="Ole")
    occ = occurrence(event_of(turnen))
    row = trainers.set_function(occ, theo.person, function, by=theo)
    row = trainers.hand_over(row, ole.person, by=theo)
    row = trainers.substitute(row, theo.person, by=theo)
    trainers.withdraw(row, by=head)
    past = occurrence(event_of(turnen), days=-1)
    done = trainers.set_function(past, theo.person, function, by=head)
    trainers.confirm(done, 60, by=theo)
    trainers.adjust_minutes(done, 75, by=theo)
    trainers.unconfirm(done, by=theo)
    trainers.cancel_after(past, by=head)
    schedule = make_schedule(event_of(turnen, title="Plan"))
    entry = trainers.save_schedule_trainer(schedule, theo.person, function, by=head)
    trainers.remove_schedule_trainer(entry, by=head)
    actions = set(AuditEntry.objects.values_list("action", flat=True))
    expected = {
        "trainer_assign",
        "trainer_hand_over",
        "trainer_substitute",
        "trainer_withdraw",
        "hours_confirm",
        "hours_adjust",
        "hours_unconfirm",
        "occurrence_not_held",
        "schedule_trainer_save",
        "schedule_trainer_remove",
    }
    assert expected <= actions
    adjusted = AuditEntry.objects.get(action="hours_adjust")
    assert adjusted.person_id == theo.person.pk and adjusted.changes
    assert AuditEntry.objects.filter(action="trainer_hand_over", person_id=ole.person.pk).exists()
