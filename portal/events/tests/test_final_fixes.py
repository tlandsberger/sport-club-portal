"""Fix-Welle nach der Gesamtprüfung von Etappe 2a: feste Übungsleiter, Auskunft, technische Verwaltung, Favoriten,
„vielleicht passend“, Leiten bei deaktivierter Abteilung, Datumswerte am Rand, Ferien und verlegte Termine."""

from datetime import date, time, timedelta

import pytest
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from portal.events import agenda, closures, participants, registration, schedules, services, trainers
from portal.events.agenda import AgendaFilter
from portal.events.forms import OccurrenceForm
from portal.events.models import EventFavorite, Participation, ParticipationStatus, Schedule
from portal.people.models import DepartmentMembership, RoleAssignment, RoleKind

from .factories import (
    client_of,
    event_of,
    function_of,
    group,
    member,
    occurrence,
    participation,
    represent,
    today,
    trainer,
    user_of,
)

pytestmark = pytest.mark.django_db

WAITLIST, REGISTERED = ParticipationStatus.WAITLIST, ParticipationStatus.REGISTERED


def billable(department, name="Trainer"):
    function = function_of(department, name=name)
    function.is_billable = True
    function.save()
    return function


def weekly_schedule(event, weeks=3):
    start = today() + timedelta(days=1)
    return Schedule.objects.create(
        event=event,
        weekday=start.weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=start,
        valid_until=start + timedelta(weeks=weeks),
    )


# 1. Feste Übungsleiter nur, wenn sie die Funktion noch übernehmen dürfen


def test_generate_skips_fixed_trainer_without_role(turnen, users):
    event = event_of(turnen)
    schedule = weekly_schedule(event)
    head = users["turnen_head"]
    theo = users["trainer"].person
    ole = trainer(turnen, first="Ole").person
    helper = function_of(turnen, name="Betreuer")
    trainers.save_schedule_trainer(schedule, theo, billable(turnen), by=head)
    trainers.save_schedule_trainer(schedule, ole, helper, by=head)
    RoleAssignment.objects.filter(person=theo, kind=RoleKind.TRAINER).delete()
    schedules.generate(schedule)
    occurrences = list(schedule.occurrences.all())
    assert occurrences
    assert not Participation.objects.filter(person=theo).exists()
    assert Participation.objects.filter(person=ole, function=helper).count() == len(occurrences)
    assert all(item.trainer_missing_since is not None for item in occurrences)


def test_generate_keeps_available_fixed_trainer(turnen, users):
    schedule = weekly_schedule(event_of(turnen))
    theo = users["trainer"].person
    trainers.save_schedule_trainer(schedule, theo, billable(turnen), by=users["turnen_head"])
    schedules.generate(schedule)
    occurrences = list(schedule.occurrences.all())
    assert Participation.objects.filter(person=theo).count() == len(occurrences) > 0
    assert all(item.trainer_missing_since is None for item in occurrences)


@pytest.mark.parametrize("problem", ["inactive_function", "no_access"])
def test_generate_skips_fixed_trainer_with_other_problems(turnen, users, problem):
    schedule = weekly_schedule(event_of(turnen))
    theo = users["trainer"].person
    function = billable(turnen)
    trainers.save_schedule_trainer(schedule, theo, function, by=users["turnen_head"])
    if problem == "inactive_function":
        function.is_active = False
        function.save()
    else:
        users["trainer"].is_active = False
        users["trainer"].save()
    schedules.generate(schedule)
    assert schedule.occurrences.exists()
    assert not Participation.objects.filter(person=theo).exists()


# 2. Auskunft (Ruling R30)


def test_export_person(turnen, users):
    event = event_of(turnen, title="Sommerfest")
    person = member(turnen, first="Kim")
    past = occurrence(event, days=-2)
    row = participation(past, person, note="Komme später", answers={})
    from portal.events.models import EventQuestion

    question = EventQuestion.objects.create(event=event, label="T-Shirt-Größe")
    row.answers = {f"q{question.pk}": "M"}
    row.save()
    theo = users["trainer"].person
    trainer_row = participation(past, theo, function=billable(turnen))
    trainer_row.minutes, trainer_row.confirmed_at = 90, timezone.now()
    trainer_row.save()
    EventFavorite.objects.create(person=person, event=event)
    data = services.export_person(person)
    [entry] = data["Teilnahmen"]
    assert entry["Veranstaltung"] == "Sommerfest" and entry["Veranstalter"] == "Abteilung Turnen"
    assert entry["Status"] == "angemeldet" and entry["Funktion"] is None
    assert entry["Angaben"] == {"T-Shirt-Größe": "M"} and entry["Hinweis"] == "Komme später"
    assert entry["Beginn"].startswith(timezone.localtime(past.starts_at).date().isoformat())
    assert [item["Veranstaltung"] for item in data["Favoriten"]] == ["Sommerfest"]
    theirs = services.export_person(theo)
    [own] = theirs["Teilnahmen"]
    assert own["Funktion"] == "Trainer" and own["Bestätigte Minuten"] == 90 and own["Stunden bestätigt am"]
    assert theirs["Favoriten"] == []


# 3. Technische Verwaltung über die Services


def admin_data(response, **changes):
    """Formulardaten aus dem Änderungsformular der technischen Verwaltung."""
    form = response.context["adminform"].form
    data = {}
    for name, field in form.fields.items():
        value = form.initial.get(name, field.initial)
        if value is None or value is False:
            continue
        if isinstance(value, list):
            data[name] = [getattr(item, "pk", item) for item in value]
        else:
            data[name] = getattr(value, "pk", value)
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


def test_admin_capacity_change_promotes(turnen, users, client_for, django_capture_on_commit_callbacks):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    first, second = member(turnen, first="Ada"), member(turnen, first="Ben")
    registration.register(occ, first, user_of(first), answers={})
    found = registration.register(occ, second, user_of(second), answers={})
    assert found.status == WAITLIST
    client = client_for("club_admin")
    url = reverse("admin:events_event_change", args=[event.pk])
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(url, admin_data(client.get(url), capacity=2))
    assert response.status_code == 302
    found.refresh_from_db()
    assert found.status == REGISTERED


def test_admin_trainers_count_change_promotes(turnen, users, client_for, django_capture_on_commit_callbacks):
    event = event_of(turnen)
    event.capacity, event.trainers_count = 1, True
    event.save()
    occ = occurrence(event)
    participation(occ, users["trainer"].person, function=billable(turnen))
    waiting = member(turnen, first="Ben")
    found = registration.register(occ, waiting, user_of(waiting), answers={})
    assert found.status == WAITLIST
    client = client_for("club_admin")
    url = reverse("admin:events_occurrence_change", args=[occ.pk])
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(url, admin_data(client.get(url), trainers_count="false"))
    assert response.status_code == 302
    found.refresh_from_db()
    assert found.status == REGISTERED


# 4. Favoriten entfernen geht immer


def test_remove_favorite_of_invisible_event(turnen):
    person = member(turnen)
    event = event_of(turnen)
    occurrence(event)
    user = user_of(person)
    agenda.set_favorite(person, event, True, by=user)
    DepartmentMembership.objects.filter(person=person).update(left_on=today() - timedelta(days=1))
    with pytest.raises(Http404):
        agenda.set_favorite(person, event, True, by=user)
    agenda.set_favorite(person, event, False, by=user)
    assert not EventFavorite.objects.exists()
    stranger = member(turnen, first="Fremd")
    EventFavorite.objects.create(person=stranger, event=event)
    with pytest.raises(Http404):  # nur eigene Personen
        agenda.set_favorite(stranger, event, False, by=user)
    assert EventFavorite.objects.filter(person=stranger).exists()


# 7. „vielleicht passend“: Wert nachtragen


def test_missing_value_hint(turnen, weight_field):
    parent = member(club=False, first="Paula")
    kid = member(turnen, first="Kim")
    represent(parent, kid)
    event = event_of(turnen)
    group(event, field_criteria={str(weight_field.pk): {"min": 20}})
    occ = occurrence(event)
    user = user_of(parent)
    [entry] = agenda.agenda(user, AgendaFilter()).entries
    [row] = entry.rows
    assert row.match_label == "vielleicht" and row.missing == "self"
    client = client_of(user)
    page = client.get(reverse("occurrence_detail", args=[occ.pk])).content.decode()
    my_data = f"{reverse('people:my_data')}?person={kid.pk}"
    assert "Ein Wert fehlt – trag ihn unter" in page and my_data in page
    register = client.get(reverse("occurrence_register", args=[occ.pk, kid.pk])).content.decode()
    assert my_data in register
    weight_field.self_editable = False
    weight_field.save()
    [entry] = agenda.agenda(user, AgendaFilter()).entries
    assert entry.rows[0].missing == "other"
    register = client.get(reverse("occurrence_register", args=[occ.pk, kid.pk])).content.decode()
    assert "Ein Wert fehlt, den der Verein oder die Abteilung pflegt." in register and my_data not in register


def test_missing_birth_date_is_not_self_fixable(turnen):
    person = member(turnen)
    event = event_of(turnen)
    group(event, min_age=6)
    occ = occurrence(event)
    user = user_of(person)
    [entry] = agenda.agenda(user, AgendaFilter()).entries
    assert entry.rows[0].missing == "other"
    person.birth_date = date(2000, 1, 1)
    person.save()
    user = type(user).objects.get(pk=user.pk)
    [entry] = agenda.agenda(user, AgendaFilter()).entries
    assert entry.rows[0].missing == ""
    page = client_of(user).get(reverse("occurrence_detail", args=[occ.pk])).content.decode()
    assert "Ein Wert fehlt" not in page


# 9. Termin leiten nur bei aktivem Veranstalter


def test_can_lead_needs_active_organizer(turnen, users):
    occ = occurrence(event_of(turnen))
    participation(occ, users["trainer"].person, function=function_of(turnen))
    assert participants.can_lead(users["turnen_head"], occ)
    assert participants.can_lead(users["trainer"], occ)
    turnen.is_active = False
    turnen.save()
    occ = type(occ).objects.select_related("event__department").get(pk=occ.pk)
    for name in ("turnen_head", "trainer", "club_head"):
        assert not participants.can_lead(users[name], occ)
    assert participants.can_see_participants(users["club_head"], occ)


# 10. Datumswerte am Rand


@pytest.mark.parametrize("month", ["0001-01", "9999-12", "0000-01"])
def test_my_hours_with_extreme_month(users, client_for, month):
    # „Meine Stunden“ ist in „Meine Abrechnung“ aufgegangen; der alte Pfad leitet weiter, auch mit altem Monat.
    response = client_for("trainer").get(reverse("my_hours"), {"monat": month})
    assert response.status_code == 302 and response.url == reverse("my_claims")


@pytest.mark.parametrize("day", ["0001-01-01", "9999-12-31"])
def test_day_plan_with_extreme_day(users, client_for, day):
    response = client_for("trainer").get(reverse("day_plan"), {"tag": day})
    assert response.status_code == 200
    assert response.context["day"] == timezone.localdate()


def occurrence_form_data(day):
    return {"date": day, "start_time": "18:00", "end_time": "19:00"}


@pytest.mark.parametrize("day", ["0001-01-01", "1899-12-31"])
def test_occurrence_form_rejects_extreme_dates(turnen, day):
    form = OccurrenceForm(occurrence_form_data(day))
    assert not form.is_valid() and form.errors["date"]
    existing = occurrence(event_of(turnen))
    existing.registration_opens_at = existing.starts_at - timedelta(days=2)
    existing.save()
    form = OccurrenceForm(occurrence_form_data(day), occurrence=existing)
    assert not form.is_valid() and form.errors["date"]


def test_occurrence_form_far_future_is_too_far(turnen):
    form = OccurrenceForm(occurrence_form_data("9999-12-31"))
    assert not form.is_valid() and form.errors["date"] == [services.TOO_FAR]


# 13. Ferien sagen verlegte Termine nicht ab (Ruling R31)


def test_closure_sync_keeps_modified_occurrence(turnen, users):
    head = users["turnen_head"]
    start = today() + timedelta(days=1)
    schedule = Schedule(event=event_of(turnen), weekday=start.weekday(), start_time=time(18), end_time=time(19))
    schedule.valid_from = start
    services.save_schedule(schedule, {}, by=head)
    moved = schedule.occurrences.get(scheduled_on=start + timedelta(days=7))
    services.update_occurrence(moved, {"location": "Halle 2"}, by=head)
    other = schedule.occurrences.get(scheduled_on=start + timedelta(days=14))
    period = closures.add_period(
        turnen, "Ferien", "Herbstferien", start + timedelta(days=7), start + timedelta(days=14), head
    )
    closures.set_schedule_closures(schedule, [period.closure], head)
    moved.refresh_from_db()
    other.refresh_from_db()
    assert moved.cancelled_at is None and moved.is_modified
    assert other.cancelled_at is not None and other.closure_period == period


# 6. Hilfe neben der Überschrift


@pytest.mark.parametrize(
    ("name", "url_name", "chapter"),
    [
        ("trainer", "agenda", "termine"),
        ("trainer", "my_claims", "abrechnung"),
        ("trainer", "day_plan", "uebungsleiter"),
        ("turnen_head", "event_list_start", "veranstaltungen"),
    ],
)
def test_help_link_on_event_pages(users, client_for, name, url_name, chapter):
    page = client_for(name).get(reverse(url_name), follow=True).content.decode()
    assert f'href="{reverse("help_chapter", args=[chapter])}"' in page
