"""Grund für die Speicherung (Spec 5.1) und Vormerkung zur Löschung (Spec 5.2)."""

from __future__ import annotations

from datetime import date, time, timedelta

import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext

from portal.core.models import AuditEntry
from portal.events.models import Event, EventFunction, Schedule, ScheduleTrainer
from portal.events.tests.factories import member, represent, role, user_of
from portal.people.models import ClubMembership, Person, RoleAssignment, RoleKind
from portal.privacy import lifecycle
from portal.privacy.models import DeletionSchedule

pytestmark = pytest.mark.django_db

TODAY = date(2026, 6, 15)


@pytest.fixture
def refresh(django_capture_on_commit_callbacks):
    """``lifecycle.refresh`` mit ausgeführten ``on_commit``-Callbacks (Nachricht nach dem Commit)."""

    def run(today: date = TODAY) -> tuple[int, int]:
        with django_capture_on_commit_callbacks(execute=True):
            return lifecycle.refresh(today)

    return run


def left(*departments, left_on: date, first="Mia", birth=None) -> Person:
    person = member(*departments, first=first, birth=birth)
    ClubMembership.objects.filter(person=person).update(left_on=left_on)
    person.department_memberships.update(left_on=left_on)
    return person


def schedule_trainer(person: Person, department, valid_until: date | None) -> ScheduleTrainer:
    event = Event.objects.create(department=department, title="Training")
    schedule = Schedule.objects.create(
        event=event,
        weekday=0,
        start_time=time(18),
        end_time=time(19),
        valid_from=date(2025, 1, 1),
        valid_until=valid_until,
    )
    function = EventFunction.objects.create(department=department, name="Trainer")
    return ScheduleTrainer.objects.create(schedule=schedule, person=person, function=function)


def test_member_is_carried(turnen):
    active = member(first="Anna")
    leaving_today = left(left_on=TODAY, first="Ben")
    leaving_later = left(left_on=TODAY + timedelta(days=30), first="Cem")
    gone = left(left_on=TODAY - timedelta(days=1), first="Dana")
    department_only = member(turnen, club=False, first="Emil")
    department_left = left(turnen, left_on=TODAY - timedelta(days=1), first="Finn")
    with_role = left(left_on=date(2025, 1, 1), first="Gina")
    role(with_role, RoleKind.TRAINER, turnen)
    guest = Person.objects.create(first_name="Hans")
    role(guest, RoleKind.GUEST, turnen)
    nothing = Person.objects.create(first_name="Ida")

    carried = lifecycle.carried_ids(None, TODAY)

    assert {active.pk, leaving_today.pk, leaving_later.pk, department_only.pk, with_role.pk, guest.pk} <= carried
    assert not {gone.pk, department_left.pk, nothing.pk} & carried
    assert lifecycle.carried_ids([gone.pk, active.pk], TODAY) == {active.pk}


def test_left_member_marked_three_months_after_leaving(refresh):
    person = left(left_on=date(2026, 1, 31))

    assert refresh(date(2026, 2, 1)) == (1, 0)

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == date(2026, 1, 31)
    assert schedule.due_on == date(2026, 4, 30)
    assert lifecycle.schedule_of(person) == schedule
    assert lifecycle.schedules([person.pk]) == {person.pk: schedule}
    entry = AuditEntry.objects.get(person_id=person.pk, action="deletion_scheduled")
    assert entry.summary == "Löschung vorgemerkt zum 30.04.2026"
    assert entry.area == "privacy"
    assert entry.actor_name == ""


def test_due_date():
    assert lifecycle.due_date(date(2026, 1, 31), date(2026, 1, 31)) == date(2026, 4, 30)
    assert lifecycle.due_date(date(2025, 11, 30), date(2026, 1, 31)) == date(2026, 2, 28)
    assert lifecycle.due_date(date(2026, 3, 15), date(2026, 3, 16)) == date(2026, 6, 15)


def test_minimum_notice_period(refresh):
    """Austritt rückwirkend vor 5 Monaten eingetragen: Löschdatum Tag der Nachricht + 1 Monat."""
    person = left(left_on=TODAY - timedelta(days=150))

    refresh(TODAY)

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == TODAY - timedelta(days=150)
    assert schedule.due_on == date(2026, 7, 15)


def test_unbound_since():
    person = left(left_on=date(2026, 1, 31))
    assert lifecycle.unbound_since(person, TODAY) == date(2026, 1, 31)
    nothing = Person.objects.create(first_name="Ida")
    assert lifecycle.unbound_since(nothing, TODAY) == TODAY


def test_representative_of_carried_minor_is_carried(turnen):
    parent = left(left_on=date(2024, 1, 1), first="Pia")
    child = member(turnen, first="Kim", birth=date(2015, 5, 1))
    represent(parent, child)
    assert parent.pk in lifecycle.carried_ids(None, TODAY)

    # Volljährig: Vertretung trägt nicht mehr.
    child.birth_date = date(2008, 6, 15)
    child.save()
    assert parent.pk not in lifecycle.carried_ids([parent.pk], TODAY)
    assert parent.pk in lifecycle.carried_ids([parent.pk], TODAY - timedelta(days=1))

    # Minderjährig, aber selbst nicht mehr getragen: trägt nicht.
    child.birth_date = date(2015, 5, 1)
    child.save()
    ClubMembership.objects.filter(person=child).update(left_on=date(2025, 1, 1))
    child.department_memberships.update(left_on=date(2025, 1, 1))
    assert not {parent.pk, child.pk} & lifecycle.carried_ids(None, TODAY)


def test_fixed_schedule_trainer_is_carried(turnen):
    running = left(left_on=date(2024, 1, 1), first="Rita")
    open_ended = left(left_on=date(2024, 1, 1), first="Olaf")
    expired = left(left_on=date(2024, 1, 1), first="Erik")
    schedule_trainer(running, turnen, TODAY)
    schedule_trainer(open_ended, turnen, None)
    schedule_trainer(expired, turnen, TODAY - timedelta(days=1))

    carried = lifecycle.carried_ids(None, TODAY)

    assert {running.pk, open_ended.pk} <= carried
    assert expired.pk not in carried
    assert lifecycle.unbound_since(expired, TODAY) == TODAY - timedelta(days=1)


def test_user_alone_does_not_carry(refresh):
    user = user_of(Person.objects.create(first_name="Ulf"))

    assert user.person_id not in lifecycle.carried_ids(None, TODAY)
    refresh(TODAY)

    schedule = DeletionSchedule.objects.get(person_id=user.person_id)
    assert schedule.unbound_since == TODAY
    assert schedule.due_on == date(2026, 9, 15)


def test_mark_removed_when_role_returns(refresh, turnen):
    person = left(left_on=date(2026, 1, 31))
    person.email = "mia@example.org"
    person.save()
    refresh(TODAY)
    assert lifecycle.schedule_of(person) is not None

    role(person, RoleKind.TRAINER, turnen)
    assert refresh(TODAY + timedelta(days=1)) == (0, 1)

    assert lifecycle.schedule_of(person) is None
    entry = AuditEntry.objects.get(person_id=person.pk, action="deletion_unscheduled")
    assert entry.summary == "Vormerkung aufgehoben"

    # Neue Vormerkung, neue Nachricht.
    RoleAssignment.objects.filter(person=person).delete()
    assert refresh(TODAY + timedelta(days=2)) == (1, 0)
    assert len(mail.outbox) == 2
    # Beim Lauf am 16.06. war die Person noch getragen (Merker).
    assert lifecycle.schedule_of(person).due_on == date(2026, 9, 16)


def test_exit_moved_later_restarts_period(refresh):
    person = left(left_on=date(2026, 1, 31))
    refresh(date(2026, 2, 1))

    ClubMembership.objects.filter(person=person).update(left_on=date(2026, 2, 28))
    assert refresh(date(2026, 3, 1)) == (1, 0)

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == date(2026, 2, 28)
    assert schedule.due_on == date(2026, 5, 28)


def test_notice_recipients(refresh, turnen):
    # Eigener Benutzer, auch deaktiviert
    own = left(left_on=date(2026, 1, 31), first="Olga")
    own_user = user_of(own)
    own_user.is_active = False
    own_user.save()
    # Ohne Benutzer: aktive Benutzer der Vertreter
    child = left(turnen, left_on=date(2026, 1, 31), first="Kim", birth=date(2015, 5, 1))
    child.email = "kim@example.org"
    child.save()
    parent = member(first="Paula")
    parent_user = user_of(parent)
    inactive_parent = member(first="Peer")
    inactive_user = user_of(inactive_parent)
    inactive_user.is_active = False
    inactive_user.save()
    represent(parent, child)
    represent(inactive_parent, child)
    # Nur die E-Mail-Adresse der Person
    plain = left(left_on=date(2026, 1, 31), first="Pit")
    plain.email = "pit@example.org"
    plain.save()
    # Niemand
    nobody = left(left_on=date(2026, 1, 31), first="Nele")

    refresh(TODAY)

    by_recipient = {message.to[0]: message for message in mail.outbox}
    assert set(by_recipient) == {own_user.email, parent_user.email, "pit@example.org"}
    assert by_recipient[own_user.email].subject.endswith("Löschung deiner Daten am 15.07.2026")
    assert by_recipient[parent_user.email].subject.endswith("Löschung der Daten von Kim Muster am 15.07.2026")
    assert by_recipient["pit@example.org"].subject.endswith("Löschung deiner Daten am 15.07.2026")
    assert "Hallo Paula" in by_recipient[parent_user.email].body
    assert "15.07.2026" in by_recipient[parent_user.email].body
    assert "/meine-daten/" in by_recipient[parent_user.email].body
    # Ohne Anmeldung: Auskunft beim Verein anfragen
    assert "/meine-daten/" not in by_recipient["pit@example.org"].body
    assert "/meine-daten/" not in by_recipient[own_user.email].body
    assert len(by_recipient[own_user.email].alternatives) == 1
    sent = dict(DeletionSchedule.objects.values_list("person_id", "notice_sent_at"))
    assert all(sent[pk] is not None for pk in (own.pk, child.pk, plain.pk))
    assert sent[nobody.pk] is None


def test_notice_sent_once(refresh):
    person = left(left_on=date(2026, 1, 31))
    person.email = "mia@example.org"
    person.save()

    assert refresh(TODAY) == (1, 0)
    assert refresh(TODAY + timedelta(days=1)) == (0, 0)

    assert len(mail.outbox) == 1
    assert DeletionSchedule.objects.get(person=person).notice_sent_at is not None


def test_notice_after_commit(django_capture_on_commit_callbacks):
    person = left(left_on=date(2026, 1, 31))
    person.email = "mia@example.org"
    person.save()

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        lifecycle.refresh(TODAY)

    assert mail.outbox == []
    assert callbacks


def _queries(func) -> int:
    with CaptureQueriesContext(connection) as context:
        func()
    return len(context.captured_queries)


def _population(count: int, turnen) -> None:
    for number in range(count):
        member(turnen, first=f"A{number}")
        parent = left(left_on=date(2024, 1, 1), first=f"B{number}")
        represent(parent, member(first=f"C{number}", birth=date(2015, 1, 1)))
        schedule_trainer(left(left_on=date(2024, 1, 1), first=f"D{number}"), turnen, None)
        left(left_on=date(2026, 1, 31), first=f"E{number}")


def test_refresh_query_count(refresh, turnen):
    _population(1, turnen)
    refresh(TODAY)
    few = _queries(lambda: lifecycle.refresh(TODAY))
    few_carried = _queries(lambda: lifecycle.carried_ids(None, TODAY))

    _population(4, turnen)
    refresh(TODAY)
    many = _queries(lambda: lifecycle.refresh(TODAY))
    many_carried = _queries(lambda: lifecycle.carried_ids(None, TODAY))

    assert many == few
    assert many_carried == few_carried
    assert DeletionSchedule.objects.count() == 5


def test_daily_job_registered():
    from portal.core import scheduler
    from portal.privacy import jobs

    assert jobs.daily in scheduler._daily


# Merker für undatierte Gründe (Rolle, Vertretung, Zeitplan)


def test_backdated_exit_uses_exit_date(refresh):
    """Lauf am 13.02., danach Austritt zum 31.01. eingetragen, Lauf am 14.02.: Wegfall ist das Austrittsdatum."""
    person = member()
    refresh(date(2026, 2, 13))
    ClubMembership.objects.filter(person=person).update(left_on=date(2026, 1, 31))

    refresh(date(2026, 2, 14))

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == date(2026, 1, 31)
    assert schedule.due_on == date(2026, 4, 30)


def test_role_removed_after_old_exit_uses_last_marker(refresh, turnen):
    from portal.privacy.models import UndatedCarry

    person = left(left_on=date(2024, 1, 31))
    role(person, RoleKind.TRAINER, turnen)
    refresh(date(2026, 6, 13))
    refresh(date(2026, 6, 14))
    assert lifecycle.schedule_of(person) is None
    assert UndatedCarry.objects.get(person=person).last_on == date(2026, 6, 14)

    RoleAssignment.objects.filter(person=person).delete()
    refresh(TODAY)

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == date(2026, 6, 14)
    assert schedule.due_on == date(2026, 9, 14)


def test_first_run_with_old_exit_uses_minimum_notice(refresh):
    person = left(left_on=date(2023, 3, 31))

    refresh(TODAY)

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == date(2023, 3, 31)
    assert schedule.due_on == date(2026, 7, 15)


def test_representation_ended_gets_three_months(refresh, turnen):
    from portal.people.models import Representation

    parent = left(left_on=date(2020, 1, 31), first="Pia")
    child = member(turnen, first="Kim", birth=date(2008, 6, 15))
    represent(parent, child)
    refresh(date(2026, 6, 14))
    assert lifecycle.schedule_of(parent) is None

    # Am 18. Geburtstag wird die Vertretung gelöst (Task 4), danach der Lauf.
    Representation.objects.filter(representative=parent).delete()
    refresh(TODAY)

    schedule = DeletionSchedule.objects.get(person=parent)
    assert schedule.unbound_since == date(2026, 6, 14)
    assert schedule.due_on == date(2026, 9, 14)


def test_existing_schedule_not_moved_by_later_runs(refresh):
    person = left(left_on=date(2026, 1, 31))
    refresh(date(2026, 2, 1))
    refresh(date(2026, 2, 2))
    refresh(date(2026, 2, 3))

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.unbound_since == date(2026, 1, 31)
    assert schedule.due_on == date(2026, 4, 30)


# Nachricht nur bei erfolgreichem Versand als verschickt festhalten, sonst nachholen


@pytest.fixture
def portal_mail(settings):
    """Das echte Mail-Backend des Portals, ohne Testverzeichnis und ohne Entwicklungsmodus: Ohne Einstellungen unter
    „Verein“ → „E-Mail-Versand“ wird jede Mail verworfen (0 verschickt)."""
    settings.MAILERS = {"default": {"BACKEND": "portal.club.mail.PortalEmailBackend"}}
    settings.DEBUG = False
    settings.TEST_MAIL_DIR = None


def _configure_smtp(monkeypatch, *, works: bool) -> list[str]:
    """SMTP-Server einrichten; ``works=False`` lässt jeden Versand mit einem SMTP-Fehler scheitern."""
    import smtplib

    from portal.club.models import MailSettings

    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    sent: list[str] = []

    def send_messages(self, messages):
        if not works:
            raise smtplib.SMTPException("Abgelehnt")
        sent.extend(message.to[0] for message in messages)
        return len(messages)

    monkeypatch.setattr("django.core.mail.backends.smtp.EmailBackend.send_messages", send_messages)
    return sent


def test_send_template_mail_returns_count(portal_mail, monkeypatch):
    from portal.accounts.services import send_template_mail

    context = {"greeting": "Hallo Mia", "name": "Mia", "own": True, "can_sign_in": False, "due": "15.07.2026"}
    assert send_template_mail("Betreff", "privacy/email/scheduled", context, "mia@example.org") == 0
    _configure_smtp(monkeypatch, works=True)
    assert send_template_mail("Betreff", "privacy/email/scheduled", context, "mia@example.org") == 1


def test_dropped_notice_is_not_sent_and_caught_up(refresh, portal_mail, monkeypatch, caplog):
    from portal.privacy import deletion

    person = left(left_on=date(2026, 1, 31))
    person.email = "mia@example.org"
    person.save()

    with caplog.at_level("WARNING"):
        assert refresh(TODAY) == (1, 0)
    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.notice_sent_at is None
    assert schedule.due_on == date(2026, 7, 15)

    # Am Löschdatum ohne Nachricht: nicht löschen, auch nicht ohne Versand am selben Tag.
    with caplog.at_level("WARNING"):
        refresh(date(2026, 7, 15))
    assert deletion.run(date(2026, 7, 15)) == 0
    assert Person.objects.filter(pk=person.pk).exists()
    assert DeletionSchedule.objects.get(person=person).notice_sent_at is None

    # Am nächsten Lauf mit Versand: Nachricht nachgeholt, Löschdatum frühestens einen Monat danach.
    sent = _configure_smtp(monkeypatch, works=True)
    assert refresh(date(2026, 7, 31)) == (0, 0)

    assert sent == ["mia@example.org"]
    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.notice_sent_at is not None
    assert schedule.due_on == date(2026, 8, 31)
    assert schedule.unbound_since == date(2026, 1, 31)
    assert AuditEntry.objects.filter(person_id=person.pk, action="deletion_postponed").exists()
    assert deletion.run(date(2026, 8, 30)) == 0
    # Weitere Läufe schicken nichts mehr und schieben nichts.
    refresh(date(2026, 8, 1))
    assert sent == ["mia@example.org"]
    assert DeletionSchedule.objects.get(person=person).due_on == date(2026, 8, 31)


def test_smtp_error_notice_is_caught_up(refresh, portal_mail, monkeypatch, caplog):
    person = left(left_on=date(2026, 1, 31))
    user = user_of(person)
    _configure_smtp(monkeypatch, works=False)

    with caplog.at_level("ERROR"):
        refresh(TODAY)

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.notice_sent_at is None
    assert "Mail-Versand fehlgeschlagen" in caplog.text

    sent = _configure_smtp(monkeypatch, works=True)
    refresh(TODAY + timedelta(days=2))

    assert sent == [user.email]
    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.notice_sent_at is not None
    # 15.07. liegt vor 17.06. + 1 Monat: verschoben auf den 17.07.
    assert schedule.due_on == date(2026, 7, 17)


def test_caught_up_notice_keeps_later_due_date(refresh, portal_mail, monkeypatch, caplog):
    """Wegfall + 3 Monate liegt nach Versandtag + 1 Monat: Das Löschdatum bleibt."""
    person = left(left_on=TODAY - timedelta(days=1))
    person.email = "mia@example.org"
    person.save()
    with caplog.at_level("WARNING"):
        refresh(TODAY)
    assert DeletionSchedule.objects.get(person=person).due_on == date(2026, 9, 14)

    _configure_smtp(monkeypatch, works=True)
    refresh(TODAY + timedelta(days=1))

    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.notice_sent_at is not None
    assert schedule.due_on == date(2026, 9, 14)
    assert not AuditEntry.objects.filter(person_id=person.pk, action="deletion_postponed").exists()


def test_caught_up_notice_month_end(refresh, portal_mail, monkeypatch, caplog):
    """Versand am 31.01.: Löschdatum frühestens am Monatsletzten des Folgemonats."""
    person = left(left_on=date(2025, 6, 30))
    person.email = "mia@example.org"
    person.save()
    with caplog.at_level("WARNING"):
        refresh(date(2026, 1, 2))

    _configure_smtp(monkeypatch, works=True)
    refresh(date(2026, 1, 31))

    assert DeletionSchedule.objects.get(person=person).due_on == date(2026, 2, 28)


def test_without_recipient_nothing_caught_up(refresh, portal_mail, monkeypatch):
    from portal.privacy import deletion

    person = left(left_on=date(2026, 1, 31))
    sent = _configure_smtp(monkeypatch, works=True)

    refresh(TODAY)
    refresh(TODAY + timedelta(days=1))

    assert sent == []
    schedule = DeletionSchedule.objects.get(person=person)
    assert schedule.notice_sent_at is None
    assert schedule.due_on == date(2026, 7, 15)
    assert deletion.run(date(2026, 7, 15)) == 1
    assert not Person.objects.filter(pk=person.pk).exists()


def test_catch_up_sends_after_commit(portal_mail, monkeypatch, django_capture_on_commit_callbacks, caplog):
    """Nachgeholt wird außerhalb einer Transaktion; das Festhalten ist eine eigene kurze Transaktion."""
    person = left(left_on=date(2026, 1, 31))
    person.email = "mia@example.org"
    person.save()
    with caplog.at_level("WARNING"), django_capture_on_commit_callbacks(execute=True):
        lifecycle.refresh(TODAY)

    depth: list[int] = []
    original = lifecycle.mail.send

    def spy(*args, **kwargs):
        depth.append(len(connection.atomic_blocks))
        return original(*args, **kwargs)

    monkeypatch.setattr(lifecycle.mail, "send", spy)
    _configure_smtp(monkeypatch, works=True)
    outside = len(connection.atomic_blocks)
    lifecycle.refresh(TODAY + timedelta(days=1))

    # Beim Versand ist keine Transaktion offen außer der, in der der Test selbst läuft.
    assert depth == [outside]
    assert DeletionSchedule.objects.get(person=person).notice_sent_at is not None


def test_refresh_query_count_with_pending_notice_without_recipient(refresh, turnen):
    """Offene Vormerkungen ohne Empfänger kosten keine Abfragen je Person."""
    left(left_on=date(2026, 1, 31), first="A0")
    refresh(TODAY)
    few = _queries(lambda: lifecycle.refresh(TODAY))

    for number in range(1, 5):
        left(left_on=date(2026, 1, 31), first=f"A{number}")
    refresh(TODAY)
    many = _queries(lambda: lifecycle.refresh(TODAY))

    assert DeletionSchedule.objects.filter(notice_sent_at__isnull=True).count() == 5
    assert many == few
