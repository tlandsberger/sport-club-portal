"""Benachrichtigungen zu Terminen (Spec 6.7–6.10); ohne Gerät für Push-Benachrichtigungen landen sie per Mail."""

from __future__ import annotations

from datetime import time, timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from portal.core import scheduler
from portal.events import closures, notices, registration, services, trainers
from portal.events.models import (
    EventFavorite,
    EventQuestion,
    Participation,
    ParticipationStatus,
    Schedule,
    TargetMode,
)
from portal.notifications import services as notifications
from portal.notifications.models import SentNotification
from portal.notifications.services import Action
from portal.people.models import RoleKind

from .factories import (
    event_of,
    function_of,
    group,
    member,
    occurrence,
    participation,
    represent,
    role,
    today,
    trainer,
    user_of,
)

pytestmark = pytest.mark.django_db

JOBS = [
    notices.notify_registration_open,
    notices.notify_deadlines,
    notices.notify_confirm_hours,
    notices.notify_trainer_missing,
]


@pytest.fixture(autouse=True)
def _registered(_isolated_hooks):
    notices.register_hooks()
    notices.register_actions()


@pytest.fixture
def run(django_capture_on_commit_callbacks):
    """Führt etwas aus und verschickt die Nachrichten (nach dem Commit)."""

    def runner(job, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return job(*args, **kwargs)

    return runner


@pytest.fixture
def sent(monkeypatch):
    """Alle Aufrufe von ``notify`` (auch doppelte), zusätzlich zum echten Versand."""
    calls = []
    real = notifications.notify

    def spy(user, **kwargs):
        done = real(user, **kwargs)
        if done:
            calls.append({"user": user, **kwargs, "actions": list(kwargs.get("actions", ()))})
        return done

    monkeypatch.setattr(notifications, "notify", spy)
    return calls


def aged(occ, minutes=120):
    """Termin, der schon vor ``minutes`` Minuten angelegt wurde („Anmeldung offen“ wartet sonst)."""
    occ.created_at = timezone.now() - timedelta(minutes=minutes)
    occ.save(update_fields=["created_at"])
    return occ


def adult(*departments, first="Ada", **kwargs):
    """Mitglied mit eigenem Benutzer."""
    person = member(*departments, first=first, **kwargs)
    return person, user_of(person)


def head_of(department=None, first="Hanna"):
    person, user = adult(*([department] if department else []), first=first)
    role(person, RoleKind.DEPARTMENT_HEAD if department else RoleKind.CLUB_HEAD, department)
    return person, user


def billable(department, name="Trainer"):
    function = function_of(department, name=name)
    function.is_billable = True
    function.save()
    return function


def to(calls):
    return sorted(call["user"].email for call in calls)


def set_up_trainer(department, first="Theo"):
    user = trainer(department, first=first)
    return user.person, user


# Absage, Änderung


def test_cancel_notifies_participants_and_trainers_once_per_user(turnen, run, sent):
    occ = occurrence(event_of(turnen))
    anna, anna_user = adult(turnen, first="Anna")
    parent, parent_user = adult(first="Paula")
    kids = [member(turnen, first="Kim"), member(turnen, first="Kai")]
    represent(parent, *kids)
    theo, theo_user = set_up_trainer(turnen)
    gone, _ = adult(turnen, first="Gina")
    head, head_user = head_of(turnen)
    participation(occ, anna)
    participation(occ, kids[0])
    participation(occ, kids[1], status=ParticipationStatus.WAITLIST)
    participation(occ, theo, function=function_of(turnen))
    participation(occ, gone, status=ParticipationStatus.CANCELLED)
    participation(occ, head)
    run(services.cancel, occ, head_user, reason="Halle gesperrt")
    assert to(sent) == sorted([anna_user.email, parent_user.email, theo_user.email])  # nicht wer absagt
    occ.refresh_from_db()
    stamp = int(occ.cancelled_at.timestamp() * 1000)
    assert {c["key"] for c in sent} == {f"cancelled:{occ.pk}:{stamp}:{c['user'].pk}" for c in sent}
    assert all(c["department"] == turnen and c["kind"] == "cancelled" for c in sent)
    assert "Halle gesperrt" in sent[0]["body"] and sent[0]["title"].startswith("Abgesagt: Training")
    assert len(mail.outbox) == 3


def test_uncancel_and_change_notify_participants(turnen, run, sent):
    occ = occurrence(event_of(turnen))
    anna, anna_user = adult(turnen, first="Anna")
    participation(occ, anna)
    run(services.cancel, occ, None)
    sent.clear()
    run(services.uncancel, occ, None)
    assert to(sent) == [anna_user.email] and "findet doch statt" in sent[0]["body"]
    sent.clear()
    run(services.update_occurrence, occ, {"location": "Halle Nord"}, None)
    assert to(sent) == [anna_user.email]
    assert sent[0]["kind"] == "changed" and "Halle Nord" in sent[0]["body"] and sent[0]["department"] == turnen
    assert sent[0]["key"].startswith(f"changed:{occ.pk}:")
    sent.clear()
    run(services.update_occurrence, occ, {"note": "Turnschuhe"}, None)
    assert sent == []


def test_event_location_change_bundled_for_upcoming_without_own_location(turnen, run, sent):
    event = event_of(turnen)
    first, second = occurrence(event, days=3), occurrence(event, days=10)
    own_place = occurrence(event, days=17)
    own_place.location = "Waldplatz"
    own_place.save()
    past = occurrence(event, days=-3)
    anna, anna_user = adult(turnen, first="Anna")
    ben, _ben_user = adult(turnen, first="Ben")
    for occ in (first, second, past):
        participation(occ, anna)
    participation(own_place, ben)
    before = services.event_snapshot(event)
    event.location = "Neue Halle"
    run(services.update_event, event, before, by=None)
    assert to(sent) == [anna_user.email]
    assert sent[0]["title"] == "Geändert: Training" and sent[0]["department"] == turnen
    assert "Neue Halle" in sent[0]["body"] and "2 Termine" in sent[0]["body"]
    sent.clear()
    run(services.update_event, event, services.event_snapshot(event), by=None)
    assert sent == []


# Nachrücken, Zielgruppe


def test_promoted_with_unregister_button(turnen, run, sent):
    event = event_of(turnen)
    event.capacity = 1
    event.save()
    occ = occurrence(event)
    anna, anna_user = adult(turnen, first="Anna")
    ben, ben_user = adult(turnen, first="Ben")
    first = participation(occ, anna)
    waiting = participation(occ, ben, status=ParticipationStatus.WAITLIST)
    run(registration.unregister, first, anna_user)
    assert to(sent) == [ben_user.email]
    call = sent[0]
    assert call["kind"] == "promoted" and call["key"].startswith(f"promoted:{occ.pk}:{ben.pk}:")
    assert call["department"] == turnen and "Du bist" in call["body"]
    [button] = call["actions"]
    token = button.token(ben_user)
    assert not notifications.run_action(button.token(anna_user)).ok  # fremde Teilnahme
    waiting.refresh_from_db()
    assert waiting.status == ParticipationStatus.REGISTERED
    result = run(notifications.run_action, token)
    assert result.ok and "abgemeldet" in result.message
    waiting.refresh_from_db()
    assert waiting.status == ParticipationStatus.CANCELLED


def test_off_target_goes_to_trainers_of_the_occurrence_else_to_leaders(turnen, run, sent):
    event = event_of(turnen)
    event.target_mode = TargetMode.RECOMMENDED
    event.save()
    group(event, max_age=10)
    theo, theo_user = set_up_trainer(turnen)
    _head, head_user = head_of(turnen)
    admin, _admin_user = adult(turnen, first="Ulf")
    role(admin, RoleKind.DEPARTMENT_ADMIN, turnen)
    anna, anna_user = adult(turnen, first="Anna", birth=today().replace(year=today().year - 30, day=1))
    with_trainer, without = occurrence(event), occurrence(event, days=8)
    participation(with_trainer, theo, function=function_of(turnen))
    run(registration.register, with_trainer, anna, anna_user, answers={})
    assert to(sent) == [theo_user.email]
    assert sent[0]["key"].startswith(f"off_target:{with_trainer.pk}:{anna.pk}:")
    assert "Anna Muster" in sent[0]["body"] and sent[0]["department"] == turnen
    sent.clear()
    run(registration.register, without, anna, anna_user, answers={})
    assert to(sent) == [head_user.email]


# Übungsleiter


def test_function_changed_goes_to_the_affected_person(turnen, run, sent):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    theo, theo_user = set_up_trainer(turnen)
    _head, head_user = head_of(turnen)
    row = run(trainers.set_function, occ, theo, function, head_user)
    assert to(sent) == [theo_user.email] and sent[0]["department"] == turnen
    assert sent[0]["key"].startswith(f"function:{occ.pk}:{theo.pk}:assigned:")
    sent.clear()
    run(trainers.withdraw, row, head_user)
    assert to(sent) == [theo_user.email] and "ausgetragen" in sent[0]["body"]
    sent.clear()
    run(trainers.set_function, occ, theo, function, theo_user)
    assert sent == []


def test_handed_over_informs_those_who_did_not_act(turnen, run, sent):
    occ = occurrence(event_of(turnen))
    function = function_of(turnen)
    theo, theo_user = set_up_trainer(turnen)
    ole, ole_user = set_up_trainer(turnen, first="Ole")
    ina, ina_user = set_up_trainer(turnen, first="Ina")
    _head, head_user = head_of(turnen)
    row = participation(occ, theo, function=function)
    given = run(trainers.hand_over, row, ole, theo_user)
    assert to(sent) == [ole_user.email] and "Theo" in sent[0]["body"]
    sent.clear()
    taken = run(trainers.substitute, given, ina, ina_user)
    assert to(sent) == [ole_user.email] and "Ina" in sent[0]["body"]
    sent.clear()
    run(trainers.hand_over, taken, theo, head_user)
    assert to(sent) == sorted([ina_user.email, theo_user.email])
    assert all(c["department"] == turnen and c["kind"] == "hand_over" for c in sent)


def test_hand_over_after_the_end_asks_for_hours_once(turnen, run, sent):
    occ = occurrence(event_of(turnen), days=-1)
    function = billable(turnen)
    theo, _theo_user = set_up_trainer(turnen)
    ole, ole_user = set_up_trainer(turnen, first="Ole")
    _head, head_user = head_of(turnen)
    row = participation(occ, theo, function=function)
    run(trainers.hand_over, row, ole, head_user)
    asked = [c for c in sent if c["user"] == ole_user]
    assert [c["key"] for c in asked] == [f"confirm:{occ.pk}:{ole.pk}:{ole_user.pk}"]
    assert asked[0]["title"] == "Stunden bestätigen" and asked[0]["actions"][0].title == "Bestätigen"
    sent.clear()
    run(notices.notify_confirm_hours)
    assert sent == []


def test_trainer_missing_per_loss_to_leaders_and_reminder_once(turnen, run, sent):
    occ = occurrence(event_of(turnen), days=5)
    function = billable(turnen)
    theo, theo_user = set_up_trainer(turnen)
    _head, head_user = head_of(turnen)
    _other_head, _ = head_of(None, first="Vera")
    row = participation(occ, theo, function=function)
    run(trainers.withdraw, row, theo_user)
    assert to(sent) == [head_user.email]
    occ.refresh_from_db()
    stamp = int(occ.trainer_missing_since.timestamp() * 1000)
    assert sent[0]["key"] == f"trainer_missing:{occ.pk}:{stamp}:{head_user.pk}"
    assert sent[0]["kind"] == "trainer_missing"
    assert sent[0]["department"] == turnen
    row = run(trainers.set_function, occ, theo, function, theo_user)
    sent.clear()
    run(trainers.withdraw, row, theo_user)
    assert to(sent) == [head_user.email]  # erneuter Ausfall: erneute Nachricht
    sent.clear()
    run(notices.notify_trainer_missing)
    assert sent == []  # noch zu früh
    later = occ.starts_at - timedelta(days=1)
    run(notices.notify_trainer_missing, now=later)
    run(notices.notify_trainer_missing, now=later)
    assert [c["key"] for c in sent] == [f"trainer_missing_reminder:{occ.pk}:{head_user.pk}"]


def test_club_event_leaders_are_club_heads(turnen, run, sent):
    occ = occurrence(event_of(None), days=1)
    occ.trainer_missing_since = timezone.now()
    occ.save()
    _club_head, club_user = head_of(None, first="Vera")
    head_of(turnen)
    run(notices.notify_trainer_missing)
    assert to(sent) == [club_user.email] and sent[0]["department"] is None


# Ferien


def test_closures_bundled_per_recipient_and_entry(turnen, run, sent):
    start = today() + timedelta(days=1)
    event = event_of(turnen)
    schedule = Schedule(event=event, weekday=start.weekday(), start_time=time(18), end_time=time(19), valid_from=start)
    services.save_schedule(schedule, {}, by=None)
    occs = list(schedule.occurrences.order_by("starts_at")[:3])
    parent, parent_user = adult(first="Paula")
    kid, kid_two = member(turnen, first="Kim"), member(turnen, first="Kai")
    represent(parent, kid, kid_two)
    theo, theo_user = set_up_trainer(turnen)
    _head, head_user = head_of(turnen)
    function = function_of(turnen)
    for occ in occs:
        participation(occ, kid)
        participation(occ, theo, function=function)
    participation(occs[0], kid_two)
    period = closures.add_period(turnen, "Herbstferien", "Herbstferien", start, start + timedelta(days=15), head_user)
    run(closures.set_schedule_closures, schedule, [period.closure], head_user)
    assert to(sent) == sorted([parent_user.email, theo_user.email])
    assert {c["title"] for c in sent} == {"Herbstferien: 3 Termine fallen aus"}
    assert all(c["department"] == turnen for c in sent)
    sent.clear()
    run(closures.delete_periods, [period], head_user)
    assert {c["title"] for c in sent} == {"Herbstferien: 3 Termine finden wieder statt"}
    assert len(sent) == 2


# Anmeldung offen und Anmeldeschluss


def test_registration_open_for_matching_and_favorites_once(turnen, athletics, run, sent):
    event = event_of(turnen, title="Sommerfest")
    event.target_mode = TargetMode.REQUIRED
    event.save()
    group(event, max_age=10)
    young = today().replace(year=today().year - 8, day=1)
    old = today().replace(year=today().year - 30, day=1)
    parent, parent_user = adult(first="Paula")
    kid, sibling = member(turnen, first="Kim", birth=young), member(turnen, first="Kai", birth=young)
    registered = member(turnen, first="Rea", birth=young)
    represent(parent, kid, sibling, registered)
    grown, grown_user = adult(turnen, first="Gerd", birth=old)
    unknown, unknown_user = adult(turnen, first="Uwe")  # vielleicht
    stranger, _ = adult(athletics, first="Lea", birth=young)
    EventFavorite.objects.create(person=grown, event=event)  # Vorgabe: darf sich nicht anmelden
    EventFavorite.objects.create(person=stranger, event=event)  # sieht den Termin nicht
    occ = aged(occurrence(event, days=10))
    participation(occ, registered)
    run(notices.notify_registration_open)
    run(notices.notify_registration_open)
    assert sorted((c["user"].email, c["key"]) for c in sent) == sorted(
        [
            (parent_user.email, f"registration_open:{occ.pk}:{kid.pk}:{parent_user.pk}"),
            (parent_user.email, f"registration_open:{occ.pk}:{sibling.pk}:{parent_user.pk}"),
            (unknown_user.email, f"registration_open:{occ.pk}:{unknown.pk}:{unknown_user.pk}"),
        ]
    )
    assert all(c["department"] == turnen and c["title"] == "Anmeldung offen: Sommerfest" for c in sent)
    event.target_mode = TargetMode.RECOMMENDED
    event.save()
    sent.clear()
    run(notices.notify_registration_open)
    assert to(sent) == [grown_user.email]  # Favorit, darf sich bei „Empfehlung“ anmelden


def test_registration_open_only_single_events_in_open_window(turnen, run, sent):
    adult(turnen, first="Anna")
    start = today() + timedelta(days=1)
    series = event_of(turnen, title="Serie")
    schedule = Schedule(event=series, weekday=start.weekday(), start_time=time(18), end_time=time(19), valid_from=start)
    services.save_schedule(schedule, {}, by=None)
    later = aged(occurrence(event_of(turnen, title="Später"), days=10))
    later.registration_opens_at = later.starts_at - timedelta(days=3)
    later.save()
    aged(occurrence(event_of(turnen, title="Weit weg"), days=200))  # erst, wenn der Termin näher rückt
    cancelled = aged(occurrence(event_of(turnen, title="Abgesagt"), days=10))
    cancelled.cancelled_at = timezone.now()
    cancelled.save()
    run(notices.notify_registration_open)
    assert sent == []
    run(notices.notify_registration_open, now=later.starts_at - timedelta(days=2))
    assert [c["title"] for c in sent] == ["Anmeldung offen: Später"]


def test_register_button_checks_rights_again(turnen, run, sent):
    event = event_of(turnen, title="Sommerfest")
    occ = aged(occurrence(event, days=10))
    anna, anna_user = adult(turnen, first="Anna")
    run(notices.notify_registration_open)
    assert len(sent) == 1
    [button] = sent[0]["actions"]
    assert button.title == "Anmelden" and not button.url
    _stranger, stranger_user = adult(turnen, first="Fremd")
    assert not notifications.run_action(button.token(stranger_user)).ok
    result = run(notifications.run_action, button.token(anna_user))
    assert result.ok and "angemeldet" in result.message
    assert Participation.objects.get(occurrence=occ, person=anna).status == ParticipationStatus.REGISTERED
    again = notifications.run_action(button.token(anna_user))
    assert not again.ok and "bereits" in again.message
    closed = aged(occurrence(event_of(turnen), days=10))
    closed.registration_closes_at = timezone.now() - timedelta(hours=1)
    closed.save()
    late = notifications.run_action(Action(button.name, "x", {"o": closed.pk, "p": anna.pk}).token(anna_user))
    assert not late.ok and "geschlossen" in late.message


def test_register_button_opens_page_when_questions_are_asked(turnen, run, sent):
    event = event_of(turnen, title="Sommerfest")
    EventQuestion.objects.create(event=event, label="Größe")
    occ = aged(occurrence(event, days=10))
    anna, anna_user = adult(turnen, first="Anna")
    run(notices.notify_registration_open)
    assert len(sent) == 1
    [button] = sent[0]["actions"]
    url = reverse("occurrence_register", args=[occ.pk, anna.pk])
    assert button.url == url
    result = notifications.run_action(Action(button.name, "x", {"o": occ.pk, "p": anna.pk}).token(anna_user))
    assert not result.ok and result.url == url
    assert not Participation.objects.exists()


def test_register_button_checks_questions_once_per_occurrence(turnen, run, sent, monkeypatch):
    event = event_of(turnen, title="Sommerfest")
    EventQuestion.objects.create(event=event, label="Größe")
    occ = aged(occurrence(event, days=10))
    persons = [adult(turnen, first=name)[0] for name in ("Anna", "Ben", "Cem")]
    calls = []
    real = registration.has_questions
    monkeypatch.setattr(registration, "has_questions", lambda item: calls.append(item) or real(item))
    monkeypatch.setattr(registration, "answers_form", lambda *args, **kwargs: pytest.fail("Formular je Person"))
    run(notices.notify_registration_open)
    assert len(sent) == 3 and calls == [event]
    urls = {call["actions"][0].url for call in sent}
    assert urls == {reverse("occurrence_register", args=[occ.pk, person.pk]) for person in persons}


def test_deadline_reminder(turnen, run, sent):
    occ = aged(occurrence(event_of(turnen, title="Sommerfest"), days=10))
    occ.registration_closes_at = timezone.now() + timedelta(hours=20)
    occ.save()
    anna, anna_user = adult(turnen, first="Anna")
    run(notices.notify_registration_open)
    run(notices.notify_deadlines)
    assert len(sent) == 1  # gerade erst informiert
    SentNotification.objects.update(created_at=timezone.now() - timedelta(hours=13))
    sent.clear()
    run(notices.notify_deadlines)
    run(notices.notify_deadlines)
    assert [c["key"] for c in sent] == [f"deadline:{occ.pk}:{anna.pk}:{anna_user.pk}"]
    assert sent[0]["kind"] == "deadline" and sent[0]["department"] == turnen
    assert "noch nicht angemeldet" in sent[0]["body"]


def test_no_deadline_reminder_long_before(turnen, run, sent):
    aged(occurrence(event_of(turnen), days=10))
    adult(turnen, first="Anna")
    run(notices.notify_deadlines)
    assert sent == []


def test_registration_open_waits_an_hour_without_opening_time(turnen, run, sent):
    occ = aged(occurrence(event_of(turnen), days=10), minutes=59)
    adult(turnen, first="Anna")
    run(notices.notify_registration_open)
    assert sent == []
    aged(occ, minutes=61)
    run(notices.notify_registration_open)
    assert [c["kind"] for c in sent] == ["registration_open"]


def test_registration_open_at_opening_time_needs_no_delay(turnen, run, sent):
    occ = occurrence(event_of(turnen), days=10)
    occ.registration_opens_at = timezone.now() - timedelta(minutes=1)
    occ.save()
    adult(turnen, first="Anna")
    run(notices.notify_registration_open)
    assert [c["kind"] for c in sent] == ["registration_open"]


def test_unregistered_get_neither_announcement_nor_reminder(turnen, run, sent):
    occ = aged(occurrence(event_of(turnen), days=10))
    anna, _ = adult(turnen, first="Anna")
    participation(occ, anna, status=ParticipationStatus.CANCELLED)
    run(notices.notify_registration_open)
    run(notices.notify_deadlines, now=occ.starts_at - timedelta(hours=20))
    assert sent == []


def test_deadline_without_closing_time_follows_start_and_given_now(turnen, run, sent):
    occ = aged(occurrence(event_of(turnen), days=10))
    adult(turnen, first="Anna")
    run(notices.notify_deadlines, now=occ.starts_at - timedelta(hours=25))
    assert sent == []
    run(notices.notify_registration_open)
    sent.clear()
    # Die Ruhezeit nach „Anmeldung offen“ zählt ab dem übergebenen Zeitpunkt.
    run(notices.notify_deadlines, now=occ.starts_at - timedelta(hours=23))
    assert [c["kind"] for c in sent] == ["deadline"]


# Ohne Abteilungsleiter


def test_department_without_head_falls_back_to_club_heads(turnen, run, sent):
    _club_head, club_user = head_of(None, first="Vera")
    theo, theo_user = set_up_trainer(turnen)
    occ = occurrence(event_of(turnen), days=1)
    row = participation(occ, theo, function=billable(turnen))
    run(trainers.withdraw, row, theo_user)
    assert to(sent) == [club_user.email]
    sent.clear()
    run(notices.notify_trainer_missing)
    assert to(sent) == [club_user.email]
    sent.clear()
    event = event_of(turnen, title="Kurs")
    event.target_mode = TargetMode.RECOMMENDED
    event.save()
    group(event, max_age=10)
    anna, anna_user = adult(turnen, first="Anna", birth=today().replace(year=today().year - 30, day=1))
    run(registration.register, occurrence(event), anna, anna_user, answers={})
    assert to(sent) == [club_user.email]


# Stunden bestätigen


def test_confirm_hours_after_end_and_button(turnen, run, sent, monkeypatch):
    occ = occurrence(event_of(turnen), days=-1)
    theo, theo_user = set_up_trainer(turnen)
    ole, ole_user = set_up_trainer(turnen, first="Ole")
    row = participation(occ, theo, function=billable(turnen))
    participation(occ, ole, function=function_of(turnen, name="Helfer"))
    run(notices.notify_confirm_hours, now=occ.ends_at - timedelta(minutes=1))
    assert sent == []
    run(notices.notify_confirm_hours)
    run(notices.notify_confirm_hours)
    assert [c["key"] for c in sent] == [f"confirm:{occ.pk}:{theo.pk}:{theo_user.pk}"]
    calls = []
    monkeypatch.setattr(notices, "_ask_for_hours", lambda *args, **kwargs: calls.append(args))
    run(notices.notify_confirm_hours)
    assert calls == []  # schon gefragte Personen werden vorab aussortiert
    confirm, adjust = sent[0]["actions"]
    assert adjust.url == reverse("my_claims") and sent[0]["department"] == turnen
    assert not notifications.run_action(confirm.token(ole_user)).ok
    result = run(notifications.run_action, confirm.token(theo_user))
    assert result.ok and "60 Minuten" in result.message
    row.refresh_from_db()
    assert row.confirmed_at is not None and row.minutes == 60
    assert run(notifications.run_action, confirm.token(theo_user)).ok  # schon bestätigt


def test_jobs_are_idempotent(turnen, run, sent):
    aged(occurrence(event_of(turnen), days=10))
    adult(turnen, first="Anna")
    for job in [*JOBS, *JOBS]:
        run(job)
    assert len(sent) == 1


def test_job_and_actions_are_registered():
    assert [job for job in scheduler._periodic if job in JOBS] == JOBS
    assert {"event_register", "event_unregister", "event_confirm_hours"} <= set(notifications._actions)
