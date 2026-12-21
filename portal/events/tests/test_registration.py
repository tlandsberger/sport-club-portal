"""Anmelden, Abmelden, Warteliste und Nachrücken (Spec 6.6), Aktionen auf „Termine“."""

from datetime import date, datetime, time, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from portal.core.models import Area, AuditEntry
from portal.events import agenda, hooks, registration, schedules, services
from portal.events.agenda import AgendaFilter
from portal.events.models import Event, Participation, ParticipationStatus, Schedule, TargetMode
from portal.events.registration import RegistrationError
from portal.people.models import RoleKind

from .factories import (
    client_of,
    event_of,
    function_of,
    group,
    member,
    occurrence,
    participation,
    represent,
    role,
    today,
    user_of,
)

pytestmark = pytest.mark.django_db

REGISTERED, WAITLIST, CANCELLED = (
    ParticipationStatus.REGISTERED,
    ParticipationStatus.WAITLIST,
    ParticipationStatus.CANCELLED,
)


def born(age: int) -> date:
    return date(today().year - age, 6, 1)


def register_url(occ, person):
    return reverse("occurrence_register", args=[occ.pk, person.pk])


def unregister_url(occ, person):
    return reverse("occurrence_unregister", args=[occ.pk, person.pk])


def status_of(occ, person):
    return Participation.objects.get(occurrence=occ, person=person).status


def capture(name):
    calls = []
    hooks.connect(name, lambda **kwargs: calls.append(kwargs))
    return calls


def test_register_self(turnen):
    person = member(turnen)
    user = user_of(person)
    occ = occurrence(event_of(turnen))
    response = client_of(user).post(register_url(occ, person))
    assert response.status_code == 302
    found = Participation.objects.get(occurrence=occ, person=person)
    assert found.status == REGISTERED and found.registered_by == user and found.exception_by is None
    assert not found.off_target and found.function is None


def test_register_only_own_persons(turnen, athletics):
    occ = occurrence(event_of(turnen))
    stranger = member(turnen, first="Fremd")
    parent = member(turnen)
    other_department_child = member(athletics, first="Ben")
    represent(parent, other_department_child)
    user = user_of(parent)
    client = client_of(user)
    assert client.post(register_url(occ, stranger)).status_code == 404
    assert client.get(register_url(occ, stranger)).status_code == 404
    # Vertretenes Kind einer anderen Abteilung: Der Termin ist für den Vertreter sichtbar, für das Kind nicht.
    assert client.post(register_url(occ, other_department_child)).status_code == 404
    with pytest.raises(Http404):
        registration.check_register(occ, other_department_child, user)
    assert not Participation.objects.exists()


def test_register_invisible_occurrence_404(turnen, athletics):
    occ = occurrence(event_of(athletics))
    person = member(turnen)
    assert client_of(user_of(person)).post(register_url(occ, person)).status_code == 404


def test_required_mode_blocks_non_matching(turnen):
    event = event_of(turnen)
    group(event, max_age=10)
    occ = occurrence(event)
    parent = member(turnen)
    fits, too_old = member(turnen, first="Kim", birth=born(8)), member(turnen, first="Ben", birth=born(12))
    represent(parent, fits, too_old)
    user = user_of(parent)
    with pytest.raises(RegistrationError, match="Nur durch Übungs- oder Abteilungsleitung"):
        registration.register(occ, too_old, user, answers={})
    response = client_of(user).post(register_url(occ, too_old), follow=True)
    assert "Nur durch Übungs- oder Abteilungsleitung" in response.text
    assert not Participation.objects.filter(person=too_old).exists()
    registration.register(occ, fits, user, answers={})
    assert status_of(occ, fits) == REGISTERED
    # Review Focus 4: Jede Zeile hat ihren eigenen Status und Knopf.
    rows = {row.person.pk: row for row in agenda.occurrence_rows(user, occ)}
    assert rows[fits.pk].status == "angemeldet" and rows[fits.pk].action == "unregister"
    assert rows[too_old.pk].status == "" and rows[too_old.pk].action == "leader_only"
    text = client_of(user).get(reverse("occurrence_detail", args=[occ.pk])).text
    assert "Nur durch Übungs- oder Abteilungsleitung" in text
    assert register_url(occ, too_old) not in text
    assert unregister_url(occ, fits) in text


def test_recommended_sets_off_target(turnen, django_capture_on_commit_callbacks):
    event = event_of(turnen)
    event.target_mode = TargetMode.RECOMMENDED
    event.save()
    group(event, max_age=10)
    occ = occurrence(event)
    parent = member(turnen)
    too_old = member(turnen, first="Ben", birth=born(12))
    fits = member(turnen, first="Kim", birth=born(8))
    represent(parent, too_old, fits)
    user = user_of(parent)
    calls = capture("off_target")
    rows = {row.person.pk: row for row in agenda.occurrence_rows(user, occ)}
    assert rows[too_old.pk].action == "register"
    with django_capture_on_commit_callbacks(execute=True):
        found = registration.register(occ, too_old, user, answers={})
    assert found.off_target and found.status == REGISTERED
    assert calls == [{"participation": found, "by": user}]
    assert not registration.register(occ, fits, user, answers={}).off_target
    assert len(calls) == 1


def test_window_relative_and_fixed(turnen):
    event = event_of(turnen)
    start_day = today() + timedelta(days=10)
    schedule = Schedule.objects.create(
        event=event,
        weekday=start_day.weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=start_day,
        valid_until=start_day,
        opens_hours_before=48,
        closes_hours_before=2,
    )
    schedules.generate(schedule)
    relative = schedule.occurrences.get()
    starts = relative.starts_at
    assert registration.window(relative, starts - timedelta(hours=49)) == "not_yet"
    assert registration.window(relative, starts - timedelta(hours=47)) == "open"
    assert registration.window(relative, starts - timedelta(hours=2)) == "closed"
    fixed = occurrence(event, days=20)
    fixed.registration_opens_at = timezone.make_aware(datetime.combine(today() + timedelta(days=3), time(8)))
    fixed.registration_closes_at = timezone.make_aware(datetime.combine(today() + timedelta(days=5), time(20)))
    fixed.save()
    assert registration.window(fixed, fixed.registration_opens_at - timedelta(minutes=1)) == "not_yet"
    assert registration.window(fixed, fixed.registration_opens_at) == "open"
    assert registration.window(fixed, fixed.registration_closes_at) == "closed"
    unlimited = occurrence(event, days=30)
    assert registration.window(unlimited, unlimited.starts_at - timedelta(seconds=1)) == "open"
    assert registration.window(unlimited, unlimited.starts_at) == "closed"
    person = member(turnen)
    with pytest.raises(RegistrationError, match="noch nicht geöffnet"):
        registration.register(fixed, person, user_of(person), answers={})


def test_register_closed_or_cancelled(turnen):
    person = member(turnen)
    user = user_of(person)
    past = occurrence(event_of(turnen), days=-1)
    with pytest.raises(RegistrationError, match="geschlossen"):
        registration.register(past, person, user, answers={})
    cancelled = occurrence(event_of(turnen))
    services.cancel(cancelled, None)
    with pytest.raises(RegistrationError, match="abgesagt"):
        registration.register(cancelled, person, user, answers={})


def test_register_twice_refused(turnen):
    person = member(turnen)
    user = user_of(person)
    occ = occurrence(event_of(turnen))
    registration.register(occ, person, user, answers={})
    with pytest.raises(RegistrationError, match="bereits angemeldet"):
        registration.register(occ, person, user, answers={})


def test_capacity_and_waitlist_and_promote(turnen, django_capture_on_commit_callbacks):
    event = event_of(turnen)
    event.capacity = 2
    event.save()
    occ = occurrence(event)
    persons = [member(turnen, first=name) for name in ("Ada", "Ben", "Cem", "Dan")]
    users = [user_of(person) for person in persons]
    calls = capture("promoted")
    for person, user in zip(persons, users, strict=True):
        with django_capture_on_commit_callbacks(execute=True):
            registration.register(occ, person, user, answers={})
    assert [status_of(occ, person) for person in persons] == [REGISTERED, REGISTERED, WAITLIST, WAITLIST]
    rows = agenda.occurrence_rows(users[2], occ)
    assert rows[0].status == "Warteliste" and rows[0].action == "unregister"
    with django_capture_on_commit_callbacks(execute=True):
        registration.unregister(Participation.objects.get(occurrence=occ, person=persons[0]), users[0])
    assert status_of(occ, persons[0]) == CANCELLED
    assert status_of(occ, persons[2]) == REGISTERED  # zuerst auf der Warteliste
    assert status_of(occ, persons[3]) == WAITLIST
    assert [call["participation"].person for call in calls] == [persons[2]]
    # Wer sich wieder anmeldet, kommt ans Ende der Warteliste.
    with django_capture_on_commit_callbacks(execute=True):
        registration.register(occ, persons[0], users[0], answers={})
    assert status_of(occ, persons[0]) == WAITLIST
    event.capacity = 4
    with django_capture_on_commit_callbacks(execute=True):
        services.update_event(event, services.event_snapshot(Event.objects.get(pk=event.pk)), by=None)
    assert status_of(occ, persons[3]) == REGISTERED and status_of(occ, persons[0]) == REGISTERED
    assert Participation.objects.filter(occurrence=occ).count() == 4


def test_last_place_race(turnen, monkeypatch):
    """Review Focus 3: Zählt eine zweite Anmeldung noch einen freien Platz, prüft sie nach dem Schreiben erneut und
    landet auf der Warteliste; die Höchstzahl wird nie überschritten."""
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    first, second = member(turnen, first="Ada"), member(turnen, first="Ben")
    registration.register(occ, first, user_of(first), answers={})
    real = registration.taken
    counts = []

    def taken_seen_by_parallel_request(occurrence_):
        """Die erste Zählung ist veraltet (wie bei einer gleichzeitigen Anmeldung), danach wird echt gezählt."""
        counts.append(occurrence_.pk)
        return 0 if len(counts) == 1 else real(occurrence_)

    monkeypatch.setattr(registration, "taken", taken_seen_by_parallel_request)
    found = registration.register(occ, second, user_of(second), answers={})
    assert found.status == WAITLIST
    assert len(counts) >= 2  # nach dem Schreiben erneut gezählt
    assert real(occ) == 1


def test_trainers_count_towards_capacity(turnen):
    event = event_of(turnen)
    event.capacity = 2
    event.save()
    occ = occurrence(event)
    trainer = member(turnen, first="Theo")
    participation(occ, trainer, function=function_of(turnen))
    first, second = member(turnen, first="Ada"), member(turnen, first="Ben")
    first_user, second_user = user_of(first), user_of(second)
    assert registration.taken(occ) == 0
    registration.register(occ, first, first_user, answers={})
    registration.register(occ, second, second_user, answers={})
    assert status_of(occ, second) == REGISTERED  # Übungsleiter zählen nicht mit
    other = occurrence(event, days=8)
    other.trainers_count = True  # am Termin abweichend von der Veranstaltung
    other.save()
    participation(other, trainer, function=function_of(turnen, name="Betreuer"))
    assert registration.taken(other) == 1
    registration.register(other, first, first_user, answers={})
    registration.register(other, second, second_user, answers={})
    assert status_of(other, first) == REGISTERED and status_of(other, second) == WAITLIST
    event.trainers_count = True
    event.save()
    other.trainers_count = False
    other.save()
    assert registration.taken(other) == 1  # Termin geht vor


def test_unregister_until_deadline(turnen):
    person = member(turnen)
    user = user_of(person)
    occ = occurrence(event_of(turnen))
    occ.registration_closes_at = occ.starts_at - timedelta(days=2)
    occ.save()
    found = registration.register(occ, person, user, answers={})
    response = client_of(user).post(unregister_url(occ, person))
    assert response.status_code == 302
    assert status_of(occ, person) == CANCELLED
    registration.register(occ, person, user, answers={})
    occ.registration_closes_at = timezone.now() - timedelta(minutes=1)
    occ.save()
    found.refresh_from_db()
    with pytest.raises(RegistrationError, match="Anmeldeschluss"):
        registration.unregister(found, user)
    response = client_of(user).post(unregister_url(occ, person), follow=True)
    assert "Anmeldeschluss" in response.text
    assert status_of(occ, person) == REGISTERED
    rows = agenda.occurrence_rows(user, occ)
    assert rows[0].status == "angemeldet" and rows[0].action == ""


def test_unregister_others_needs_lead(turnen):
    person = member(turnen)
    occ = occurrence(event_of(turnen))
    found = registration.register(occ, person, user_of(person), answers={})
    stranger = user_of(member(turnen, first="Fremd"))
    with pytest.raises(Http404):
        registration.unregister(found, stranger)
    with pytest.raises(PermissionDenied):
        registration.unregister(found, stranger, force=True)
    assert client_of(stranger).post(unregister_url(occ, person)).status_code == 404


def test_leader_can_force(turnen, users, client_for):
    person = member(turnen)
    occ = occurrence(event_of(turnen))
    registration.register(occ, person, user_of(person), answers={})
    occ.registration_closes_at = timezone.now() - timedelta(minutes=1)
    occ.save()
    response = client_for("turnen_head").post(unregister_url(occ, person))
    assert response.status_code == 302
    assert status_of(occ, person) == CANCELLED
    entry = AuditEntry.objects.filter(area=Area.EVENTS, person_id=person.pk).latest("pk")
    assert entry.action == "participation_force_unregister" and entry.actor == users["turnen_head"]
    # Übungsleiter mit Funktion am Termin leitet ihn und darf ebenso abmelden.
    registration.register(occ, person, users["turnen_head"], answers={}, exception=True)
    participation(occ, users["trainer"].person, function=function_of(turnen))
    client_for("trainer").post(unregister_url(occ, person))
    assert status_of(occ, person) == CANCELLED


def test_audit_on_register_by_representative(turnen):
    parent = member(turnen)
    child = member(turnen, first="Kim", birth=born(8))
    represent(parent, child)
    user = user_of(parent)
    occ = occurrence(event_of(turnen))
    registration.register(occ, child, user, answers={})
    entry = AuditEntry.objects.get(person_id=child.pk, action="participation_register")
    assert entry.actor == user and "angemeldet" in entry.summary


def test_participation_makes_occurrence_visible_and_touched(turnen):
    yesterday = today() - timedelta(days=1)
    person = member(turnen, left=yesterday)
    occ = occurrence(event_of(turnen))
    assert not schedules.is_touched(occ)
    found = participation(occ, person, status=WAITLIST)
    assert schedules.is_touched(occ)
    found.status = CANCELLED
    found.save()
    assert not schedules.is_touched(occ)


def test_delete_event_with_registrations_refused(turnen, users, client_for):
    event = event_of(turnen)
    occ = occurrence(event)
    person = member(turnen)
    found = participation(occ, person)
    with pytest.raises(ValidationError, match="Veranstaltung hat Anmeldungen – sage die Termine ab"):
        services.delete_event(event, None)
    response = client_for("turnen_head").post(reverse("event_delete", args=[event.pk]), {"confirmed": "1"}, follow=True)
    assert "Veranstaltung hat Anmeldungen" in response.text
    assert Event.objects.filter(pk=event.pk).exists()
    found.status = CANCELLED
    found.save()
    services.delete_event(event, None)
    assert not Event.objects.filter(pk=event.pk).exists()


def test_function_usage_counts_participations(turnen):
    function = function_of(turnen)
    unused = function_of(turnen, name="Betreuer")
    occ = occurrence(event_of(turnen))
    participation(occ, member(turnen), function=function)
    assert services.function_usage(function) == 1
    assert services.function_usage(unused) == 0
    from portal.events.models import EventFunction

    entries = EventFunction.objects.filter(department=turnen)
    assert services.usage_map(EventFunction, entries) == {function.pk: 1, unused.pk: 0}


def test_agenda_shows_status_and_buttons(turnen):
    person = member(turnen)
    user = user_of(person)
    occ = occurrence(event_of(turnen, title="Turnstunde"))
    entry = agenda.agenda(user, AgendaFilter()).entries[0]
    assert entry.rows[0].action == "register"
    text = client_of(user).get(reverse("agenda")).text
    assert register_url(occ, person) in text and "Anmelden" in text
    registration.register(occ, person, user, answers={})
    text = client_of(user).get(reverse("agenda")).text
    assert "angemeldet" in text and unregister_url(occ, person) in text


def test_trainer_without_membership_sees_but_required_blocks(turnen):
    trainer = member(club=False, first="Theo")
    role(trainer, RoleKind.TRAINER, turnen)
    occ = occurrence(event_of(turnen))
    user = user_of(trainer)
    rows = agenda.occurrence_rows(user, occ)
    assert rows[0].action == "leader_only"
    with pytest.raises(RegistrationError):
        registration.register(occ, trainer, user, answers={})


def test_register_view_redirects_to_safe_next(turnen):
    person = member(turnen)
    user = user_of(person)
    occ = occurrence(event_of(turnen))
    response = client_of(user).post(register_url(occ, person), {"next": "https://example.com/"})
    assert response.url == reverse("occurrence_detail", args=[occ.pk])
    registration.unregister(Participation.objects.get(person=person), user)
    response = client_of(user).post(register_url(occ, person), {"next": reverse("agenda")})
    assert response.url == reverse("agenda")


def test_register_button_leads_to_answers_form(turnen):
    from portal.events.models import EventQuestion
    from portal.people.models import FieldDefinition

    person = member(turnen)
    user = user_of(person)
    asking = event_of(turnen, title="Mit Fragen")
    EventQuestion.objects.create(event=asking, label="Größe")
    with_field = event_of(turnen, title="Mit Feld")
    with_field.registration_fields.add(FieldDefinition.objects.create(department=turnen, label="Gewicht"))
    plain = event_of(turnen, title="Ohne")
    occurrences = [occurrence(asking), occurrence(with_field, days=8), occurrence(plain, days=9)]
    entries = agenda.agenda(user, AgendaFilter()).entries
    assert [entry.rows[0].needs_answers for entry in entries] == [True, True, False]
    text = client_of(user).get(reverse("agenda")).text
    assert f'href="{register_url(occurrences[0], person)}?next=' in text
    assert f'action="{register_url(occurrences[2], person)}"' in text


def test_cancelled_participation_does_not_keep_visible(turnen):
    """R15: Wer ausgetreten ist, sieht einen Termin mit abgemeldeter Teilnahme nicht mehr und meldet sich nicht an."""
    person = member(turnen, left=today() - timedelta(days=1))
    user = user_of(person)
    event = event_of(turnen)
    event.target_mode = TargetMode.RECOMMENDED
    event.save()
    occ = occurrence(event)
    participation(occ, person, status=CANCELLED)
    assert client_of(user).get(reverse("occurrence_detail", args=[occ.pk])).status_code == 404
    assert client_of(user).post(register_url(occ, person)).status_code == 404
    parent = member(turnen, first="Paula")
    represent(parent, person)
    parent_user = user_of(parent)
    with pytest.raises(Http404):
        registration.register(occ, person, parent_user, answers={})
    assert [row.person for row in agenda.occurrence_rows(parent_user, occ)] == [parent]


def test_waitlist_not_skipped(turnen):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    first, second, third = (member(turnen, first=name) for name in ("Ada", "Ben", "Cem"))
    registration.register(occ, first, user_of(first), answers={})
    registration.register(occ, second, user_of(second), answers={})
    Event.objects.filter(pk=event.pk).update(capacity=2)  # ohne Nachrücken, z. B. technische Verwaltung
    assert registration.register(occ, third, user_of(third), answers={}).status == WAITLIST
    assert status_of(occ, second) == WAITLIST


def test_reregister_resets_old_row(turnen):
    person = member(turnen)
    user = user_of(person)
    occ = occurrence(event_of(turnen))
    participation(occ, person, status=CANCELLED, minutes=60, confirmed_at=timezone.now(), confirmed_by=user)
    found = registration.register(occ, person, user, answers={})
    found.refresh_from_db()
    assert (found.minutes, found.confirmed_at, found.confirmed_by) == (None, None, None)
    entry = AuditEntry.objects.get(person_id=person.pk, action="participation_register")
    assert entry.changes["Status"] == ["abgemeldet", "angemeldet"]


def test_unregister_view_rejects_function(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    found = participation(occ, users["trainer"].person, function=function_of(turnen))
    response = client_for("trainer").post(unregister_url(occ, users["trainer"].person), follow=True)
    assert "über die Einteilung" in response.text
    found.refresh_from_db()
    assert found.status == REGISTERED
    with pytest.raises(RegistrationError):
        registration.unregister(found, users["turnen_head"], force=True)


def test_trainer_lead_window(turnen, users, client_for):
    """Übungsleiter mit Funktion leiten bis 14 Tage nach dem Termin, am 15. Tag nicht mehr; Leitung immer."""
    event = event_of(turnen)
    person = member(turnen)
    function = function_of(turnen)
    for days, allowed in ((-14, True), (-15, False)):
        occ = occurrence(event, days=days)
        participation(occ, users["trainer"].person, function=function)
        participation(occ, person)
        add_url = reverse("occurrence_participant_add", args=[occ.pk])
        assert (client_for("trainer").get(add_url).status_code == 200) is allowed
        client_for("trainer").post(unregister_url(occ, person))
        assert (status_of(occ, person) == CANCELLED) is allowed
        assert client_for("turnen_head").get(add_url).status_code == 200


def test_admin_delete_participation_promotes(turnen, users, client_for, django_capture_on_commit_callbacks):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    first, second = member(turnen, first="Ada"), member(turnen, first="Ben")
    with django_capture_on_commit_callbacks(execute=True):
        found = registration.register(occ, first, user_of(first), answers={})
    with django_capture_on_commit_callbacks(execute=True):
        registration.register(occ, second, user_of(second), answers={})
    calls = capture("promoted")
    client = client_for("club_admin")
    with django_capture_on_commit_callbacks(execute=True):
        client.post(reverse("admin:events_participation_delete", args=[found.pk]), {"post": "yes"})
    assert not Participation.objects.filter(pk=found.pk).exists()
    assert status_of(occ, second) == REGISTERED and len(calls) == 1
    assert AuditEntry.objects.filter(person_id=first.pk, action="participation_delete").exists()


def test_admin_cannot_delete_event_with_registrations(turnen, users, client_for):
    event = event_of(turnen)
    found = participation(occurrence(event), member(turnen))
    client = client_for("club_admin")
    url = reverse("admin:events_event_delete", args=[event.pk])
    assert client.get(url).status_code == 403
    found.status = CANCELLED
    found.save()
    assert client.get(url).status_code == 200
