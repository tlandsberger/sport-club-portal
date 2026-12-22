"""Benachrichtigungen zur Abrechnung (Spec 5.6); ohne Gerät für Push-Benachrichtigungen landen sie per Mail."""

from __future__ import annotations

from datetime import date, datetime, time

import pytest
from django.core import mail
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.billing import notices, services
from portal.club.models import Club
from portal.core import scheduler
from portal.events import schedules
from portal.events.tests.factories import event_of, member, represent, user_of
from portal.notifications import services as notifications
from portal.people.models import RoleAssignment, RoleKind

from .conftest import add, billable, head_of, held, worked

pytestmark = pytest.mark.django_db


@pytest.fixture
def run(django_capture_on_commit_callbacks):
    """Führt etwas aus und verschickt die Nachrichten (nach dem Commit)."""

    def runner(job, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return job(*args, **kwargs)

    return runner


@pytest.fixture
def sent(monkeypatch):
    """Alle erfolgreichen Aufrufe von ``notify``."""
    calls = []
    real = notifications.notify

    def spy(user, **kwargs):
        done = real(user, **kwargs)
        if done:
            calls.append({"user": user, **kwargs})
        return done

    monkeypatch.setattr(notifications, "notify", spy)
    return calls


def at(day: date, hour: int = 9) -> datetime:
    return schedules.local_datetime(day, time(hour))


def trainer_with_rate(person, department, by, name="Trainer"):
    RoleAssignment.objects.get_or_create(person=person, kind=RoleKind.TRAINER, department=department)
    function = billable(department, name=name)
    add(person, function, date(2020, 1, 1), "15.00", by=by)
    return function


def work(department, person, function, day: date, minutes: int | None = 60):
    return worked(held(event_of(department), day), person, function, minutes)


@pytest.fixture
def theo(turnen, users):
    """Übungsleiter Theo mit einem bestätigten Einsatz im März 2026."""
    person = users["trainer"].person
    function = trainer_with_rate(person, turnen, users["club_head"])
    work(turnen, person, function, date(2026, 3, 3))
    return {"person": person, "function": function}


def emails(calls):
    return sorted(call["user"].email for call in calls)


def test_submit_notifies_deciders_not_self(turnen, users, theo, run, sent):
    claim = run(services.submit, theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 2))
    assert emails(sent) == ["club-head@example.org", "turnen-head@example.org"]
    first = sent[0]
    assert first["key"] == f"billing-submitted-{claim.pk}-{claim.submitted_at.timestamp()}:{first['user'].pk}"
    assert first["title"] == "Abrechnung eingereicht: Theo Muster, März 2026"
    assert first["body"] == "Abrechnung eingereicht: Theo Muster, März 2026, Abteilung Turnen."
    assert first["url"] == reverse("billing_claim", args=[claim.pk])
    assert first["department"] == turnen
    assert len(mail.outbox) == 2


def test_submit_skips_self_and_submitter(turnen, users, child, run, sent):
    """Ohne die Person selbst und ohne wen, der eingereicht hat; ein Vertreter mit Freigaberecht, der nicht selbst
    eingereicht hat, bekommt die Nachricht."""
    head = head_of(turnen, self_approval=True)
    represent(head.person, child)
    function = trainer_with_rate(head.person, turnen, users["club_head"])
    work(turnen, head.person, function, date(2026, 3, 3))
    run(services.submit, head.person, turnen, date(2026, 3, 1), head, date(2026, 4, 2))
    assert emails(sent) == ["club-head@example.org", "turnen-head@example.org"]

    work(turnen, child, trainer_with_rate(child, turnen, users["club_head"], "Helfer"), date(2026, 3, 4))
    args = (child, turnen, date(2026, 3, 1))
    sent.clear()
    claim = run(services.submit, *args, users["parent"], date(2026, 4, 2))
    assert emails(sent) == sorted(["club-head@example.org", head.email, "turnen-head@example.org"])

    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    sent.clear()
    run(services.submit, *args, head, date(2026, 4, 2))
    assert emails(sent) == ["club-head@example.org", "turnen-head@example.org"]


def test_resubmit_notifies_again(turnen, users, theo, run, sent):
    args = (theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 2))
    claim = run(services.submit, *args)
    run(services.send_back, claim, users["turnen_head"], "Bitte prüfen")
    sent.clear()
    run(services.submit, *args)
    assert emails(sent) == ["club-head@example.org", "turnen-head@example.org"]


def test_decision_notifies_person_or_representatives(turnen, users, child, theo, run, sent):
    claim = run(services.submit, theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 2))
    sent.clear()
    run(services.send_back, claim, users["turnen_head"], "Die Zeit am Dienstag stimmt nicht.")
    assert emails(sent) == ["trainer@example.org"]
    returned = sent[0]
    assert returned["key"] == f"billing-decided-{claim.pk}-{claim.decided_at.timestamp()}:{users['trainer'].pk}"
    assert returned["title"] == "Abrechnung zurückgegeben: März 2026"
    assert "mit Rückmeldung" in returned["body"] and "Dienstag" not in returned["body"]
    assert returned["url"] == reverse("my_claims")

    function = trainer_with_rate(child, turnen, users["club_head"], "Helfer")
    work(turnen, child, function, date(2026, 3, 4))
    child_claim = run(services.submit, child, turnen, date(2026, 3, 1), users["parent"], date(2026, 4, 2))
    sent.clear()
    run(services.approve, child_claim, users["turnen_head"])
    assert emails(sent) == ["parent@example.org"]
    assert sent[0]["title"] == "Abrechnung freigegeben: März 2026"
    assert "Die Abrechnung von Kim Beispiel" in sent[0]["body"]


def test_monthly_reminder_once(turnen, users, child, theo, run, sent):
    person = theo["person"]
    club_function = trainer_with_rate(person, turnen, users["club_head"], "Helfer")
    work(None, person, club_function, date(2026, 3, 5))
    # Kim: nur unbestätigt; Nina: bestätigt, aber schon eingereicht; Theo zusätzlich Februar (nicht Vormonat).
    work(
        turnen,
        child,
        trainer_with_rate(child, turnen, users["club_head"], "Kim-Funktion"),
        date(2026, 3, 4),
        minutes=None,
    )
    nina = member(turnen, first="Nina")
    nina_user = user_of(nina)
    work(turnen, nina, trainer_with_rate(nina, turnen, users["club_head"], "Nina-Funktion"), date(2026, 3, 6))
    services.submit(nina, turnen, date(2026, 3, 1), nina_user, date(2026, 4, 1))
    work(turnen, person, theo["function"], date(2026, 2, 3))

    run(notices.notify_open_months, at(date(2026, 4, 1), 8))
    run(notices.notify_open_months, at(date(2026, 4, 2)))
    assert sent == []
    run(notices.notify_open_months, at(date(2026, 4, 1)))
    run(notices.notify_open_months, at(date(2026, 4, 1), 15))
    assert [call["key"] for call in sent] == [f"billing-reminder-{person.pk}-2026-03:{users['trainer'].pk}"]
    assert sent[0]["title"] == "Abrechnung für März 2026 einreichen"
    assert "Verein, Abteilung Turnen" in sent[0]["body"]
    assert sent[0]["url"] == reverse("my_claims")


def test_monthly_reminder_to_representative(turnen, users, child, run, sent):
    work(turnen, child, trainer_with_rate(child, turnen, users["club_head"]), date(2026, 3, 4))
    run(notices.notify_open_months, at(date(2026, 4, 1)))
    assert emails(sent) == ["parent@example.org"]
    assert "Die Abrechnung von Kim Beispiel" in sent[0]["body"]


def test_returned_claim_counts_as_open(turnen, users, theo, run, sent):
    claim = services.submit(theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 1))
    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    run(notices.notify_open_months, at(date(2026, 4, 1)))
    assert emails(sent) == ["trainer@example.org"]


def test_deadline_reminder_only_with_deadline(turnen, users, theo, run, sent):
    run(notices.notify_deadlines, at(date(2026, 6, 1)))
    assert sent == []
    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 5, 3
    club.save()
    person = theo["person"]
    work(None, person, trainer_with_rate(person, turnen, users["club_head"], "Helfer"), date(2026, 3, 5))
    for moment in (at(date(2026, 5, 1)), at(date(2026, 6, 2)), at(date(2026, 6, 1), 8), at(date(2026, 7, 1))):
        run(notices.notify_deadlines, moment)
    assert sent == []
    run(notices.notify_deadlines, at(date(2026, 6, 1)))
    run(notices.notify_deadlines, at(date(2026, 6, 1), 12))
    user = users["trainer"].pk
    assert sorted(call["key"] for call in sent) == sorted(
        [
            f"billing-deadline-{person.pk}-{turnen.pk}-2026-03:{user}",
            f"billing-deadline-{person.pk}-verein-2026-03:{user}",
        ]
    )
    assert all("05.06.2026" in call["body"] for call in sent)


def test_no_deadline_reminder_for_submitted(turnen, users, theo, run, sent):
    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 5, 3
    club.save()
    services.submit(theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 1))
    run(notices.notify_deadlines, at(date(2026, 6, 1)))
    assert sent == []


@pytest.mark.django_db(transaction=True)
def test_notices_after_commit(turnen, users, theo, sent):
    args = (theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 2))
    with pytest.raises(RuntimeError), transaction.atomic():
        services.submit(*args)
        assert sent == []
        raise RuntimeError
    assert sent == [] and mail.outbox == []
    with transaction.atomic():
        claim = services.submit(*args)
        assert sent == []
    assert len(sent) == 2
    sent.clear()
    with pytest.raises(RuntimeError), transaction.atomic():
        services.approve(claim, users["turnen_head"])
        raise RuntimeError
    assert sent == []


@pytest.mark.parametrize(
    ("job", "moment"),
    [(notices.notify_open_months, date(2026, 4, 1)), (notices.notify_deadlines, date(2026, 6, 1))],
)
def test_second_run_is_cheap_and_writes_nothing(turnen, users, theo, run, sent, job, moment):
    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 5, 3
    club.save()

    def second_run() -> int:
        with CaptureQueriesContext(connection) as queries:
            run(job, at(moment, 10))
        assert all(query["sql"].startswith("SELECT") for query in queries.captured_queries)
        return len(queries)

    run(job, at(moment))
    assert len(sent) == 1
    one = second_run()
    for name in ("Nina", "Ole"):
        person = member(turnen, first=name)
        user_of(person)
        function = trainer_with_rate(person, turnen, users["club_head"], f"{name}-Funktion")
        work(None if name == "Ole" else turnen, person, function, date(2026, 3, 6))
    run(job, at(moment))
    assert len(sent) == 3
    assert second_run() == one <= 6
    assert len(sent) == 3


def test_jobs_are_registered():
    assert notices.notify_open_months in scheduler._periodic
    assert notices.notify_deadlines in scheduler._periodic


def test_only_deciders_are_notified(turnen, users, theo, run, sent):
    """Ohne Vereinsleiter nur der Abteilungsleiter; Administratoren nie."""
    RoleAssignment.objects.filter(kind=RoleKind.CLUB_HEAD).delete()
    run(services.submit, theo["person"], turnen, date(2026, 3, 1), users["trainer"], date(2026, 4, 2))
    assert emails(sent) == ["turnen-head@example.org"]
