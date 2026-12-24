"""Personen löschen (Spec 5.3, 5.4): Service, Vorschau und automatischer Lauf."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.core import mail
from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from portal.accounts.models import Invitation, KnownDevice, User
from portal.accounts.tests.factories import make_user
from portal.billing.models import Claim, ClaimLine, ClaimStatus, HourlyRate
from portal.compliance import catalog
from portal.compliance.models import Audience, ConsentRecord, Cycle, Declaration, Kind, Proof
from portal.core import audit
from portal.core.models import Area, AuditEntry
from portal.events import hooks
from portal.events.models import (
    CalendarFeed,
    EventFavorite,
    EventFunction,
    GuestProfile,
    Participation,
    ParticipationStatus,
    Schedule,
    ScheduleTrainer,
)
from portal.events.tests.factories import event_of, member, occurrence, participation, represent, role, user_of
from portal.notifications.models import PushNotificationSubscription
from portal.people import csv_import
from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)
from portal.privacy import deletion, holds, jobs, lifecycle
from portal.privacy.models import DeletionSchedule, UndatedCarry
from portal.shop import catalog as shop_catalog
from portal.shop import services as shop_services
from portal.shop.models import Order, OrderLine, Product, Shipment
from portal.shop.tests import factories as shop_factories

pytestmark = pytest.mark.django_db

TODAY = date(2026, 6, 15)
AUTO = deletion.REASON_EXPIRED
WISH = deletion.REASON_REQUEST


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


@pytest.fixture(autouse=True)
def _registered_holds():
    saved = holds.snapshot()
    holds.register_hold(holds.billing_holds)
    yield
    holds.restore(saved)


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Aufrufe mit ausgeführten ``on_commit``-Callbacks (Mail und Dateien nach dem Commit)."""

    def run(func, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return func(*args, **kwargs)

    return run


def club_head(first="Vera") -> User:
    return make_user(f"{first.lower()}@example.org", RoleKind.CLUB_HEAD, first_name=first)


def version(kind: str, name: str):
    data = {"kind": kind, "name": name, "audience": [Audience.TRAINERS], "is_active": True}
    if kind == Kind.DECLARATION:
        data["cycle"] = Cycle.ONCE
    if kind == Kind.PROOF:
        data |= {"validity_months": 24, "allows_attachment": True}
    template = catalog.create_template(None, data, None)
    return catalog.add_version(template, "Text der Vorlage.", True, None)


def claim(person, status, decided_at=None, month=date(2026, 2, 1)) -> Claim:
    return Claim.objects.create(
        person=person,
        month=month,
        status=status,
        submitted_at=datetime(2026, 3, 2, 10, tzinfo=UTC),
        decided_at=decided_at,
    )


def proof_with_file(person) -> Proof:
    proof = Proof(
        person=person,
        version=version(Kind.PROOF, "Erste-Hilfe-Kurs"),
        issued_on=date(2026, 1, 10),
        filename="kurs.pdf",
        submitted_at=timezone.now(),
    )
    proof.attachment.save("kurs.pdf", ContentFile(b"%PDF-1.4"), save=False)
    proof.save()
    return proof


def fixed_schedule(person, department, title="Kinderturnen") -> ScheduleTrainer:
    event = event_of(department, title=title)
    schedule = Schedule.objects.create(
        event=event, weekday=0, start_time=time(18), end_time=time(19), valid_from=date(2025, 1, 1)
    )
    function = EventFunction.objects.create(department=department, name="Trainer")
    return ScheduleTrainer.objects.create(schedule=schedule, person=person, function=function)


def due(person, on: date = TODAY, *, notice: bool = True) -> DeletionSchedule:
    """Fällige Vormerkung; ``notice=False``: Nachricht noch nicht verschickt."""
    return DeletionSchedule.objects.create(
        person=person,
        unbound_since=on - timedelta(days=92),
        due_on=on,
        notice_sent_at=timezone.now() if notice else None,
    )


def left(*departments, first="Mia") -> Person:
    return member(*departments, first=first, left=date(2026, 1, 31))


def test_delete_cascades_everything(turnen, commit):
    person = member(turnen, first="Paula")
    user = user_of(person)
    head = club_head()
    role(person, RoleKind.TRAINER, turnen)
    child = member(turnen, first="Kim")
    parent = member(first="Pia")
    represent(person, child)
    represent(parent, person)
    Invitation.objects.create(person=person, email="paula@example.org")
    KnownDevice.objects.create(user=user, fingerprint="abc")
    DepartmentProfile.objects.create(person=person, department=turnen)
    event = event_of(turnen)
    function = EventFunction.objects.create(department=turnen, name="Helfer", is_billable=True)
    worked = Participation.objects.create(occurrence=occurrence(event), person=person, function=function)
    EventFavorite.objects.create(person=person, event=event)
    CalendarFeed.objects.create(user=user, person=person)
    GuestProfile.objects.create(person=person)
    old = claim(person, ClaimStatus.APPROVED, datetime(2020, 1, 15, 10, tzinfo=UTC), month=date(2019, 12, 1))
    start = timezone.now()
    ClaimLine.objects.create(
        claim=old,
        participation=worked,
        starts_at=start,
        ends_at=start + timedelta(hours=1),
        event_title="Training",
        function_name="Helfer",
        minutes=60,
        rate=Decimal("15"),
        amount=Decimal("15"),
    )
    HourlyRate.objects.create(person=person, function=function, valid_from=date(2026, 1, 1), amount=Decimal("15"))
    Declaration.objects.create(person=person, version=version(Kind.DECLARATION, "Ehrenkodex"), given_at=timezone.now())
    proof_with_file(person)
    ConsentRecord.objects.create(
        person=person, version=version(Kind.CONSENT, "Fotos"), granted=True, recorded_at=timezone.now()
    )
    PushNotificationSubscription.objects.create(user=user, endpoint="https://push.example.org/1", p256dh="a", auth="b")
    fixed_schedule(person, turnen)
    due(person)
    UndatedCarry.objects.create(person=person, last_on=TODAY)

    commit(deletion.delete_person, person, head, WISH)

    pk = person.pk
    assert not Person.objects.filter(pk=pk).exists()
    assert not User.objects.filter(pk=user.pk).exists()
    for model in (
        ClubMembership,
        DepartmentMembership,
        RoleAssignment,
        DepartmentProfile,
        Participation,
        EventFavorite,
        CalendarFeed,
        GuestProfile,
        Claim,
        HourlyRate,
        Declaration,
        Proof,
        ConsentRecord,
        ScheduleTrainer,
        DeletionSchedule,
        UndatedCarry,
        Invitation,
    ):
        assert not model.objects.filter(person_id=pk).exists(), model
    assert not ClaimLine.objects.exists()
    assert not PushNotificationSubscription.objects.exists()
    assert not KnownDevice.objects.exists()
    assert not Representation.objects.filter(representative_id=pk).exists()
    assert not Representation.objects.filter(represented_id=pk).exists()
    # Die vertretene und die vertretende Person bleiben.
    assert Person.objects.filter(pk__in=[child.pk, parent.pk]).count() == 2


def test_delete_removes_proof_files(turnen, django_capture_on_commit_callbacks, media):
    head = club_head()
    person = member(turnen)
    path = Path(proof_with_file(person).attachment.path)
    assert path.exists()

    # Abbruch: Die Datei bleibt.
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(RuntimeError), transaction.atomic():
        deletion.delete_person(person, head, WISH)
        raise RuntimeError
    assert path.exists()
    assert Person.objects.filter(pk=person.pk).exists()

    # Vor dem Commit ist die Datei noch da, danach weg.
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        deletion.delete_person(person, head, WISH)
    assert path.exists()
    for callback in callbacks:
        callback()
    assert not path.exists()


def test_audit_after_delete(turnen, commit):
    head = club_head()
    person = member(turnen, first="Paula")
    user = user_of(person)
    other = member(turnen, first="Otto")
    audit.log(Area.PEOPLE, "update", "Paula geändert", actor=head, person_id=person.pk)
    audit.log(Area.ACCOUNTS, "login", "Angemeldet", actor=user, user_id=user.pk)
    audit.log(Area.PEOPLE, "update", "Otto geändert", actor=user, person_id=other.pk)

    commit(deletion.delete_person, person, head, WISH)

    remaining = AuditEntry.objects.filter(person_id=person.pk)
    assert [entry.summary for entry in remaining] == ["Person gelöscht (auf Wunsch)"]
    entry = remaining.get()
    assert entry.area == Area.PRIVACY
    assert entry.actor == head
    assert entry.user_id is None
    assert "Paula" not in entry.summary and not entry.changes
    assert not AuditEntry.objects.filter(user_id=user.pk).exists()
    foreign = AuditEntry.objects.get(person_id=other.pk, action="update")
    assert foreign.actor is None and foreign.actor_name == audit.DELETED_USER


def test_audit_automatic_reason(turnen, commit):
    person = left(turnen)
    due(person)

    assert commit(deletion.run, TODAY) == 1

    entry = AuditEntry.objects.get(person_id=person.pk)
    assert entry.summary == "Person gelöscht (3 Monate nach Wegfall des Grundes für die Speicherung)"
    assert entry.actor is None and entry.actor_name == ""


def test_request_needs_actor(turnen):
    person = member(turnen)

    with pytest.raises(ValueError):
        deletion.delete_person(person, None, WISH)
    with pytest.raises(ValueError):
        deletion.delete_person(person, club_head(), "irgendwas")
    assert Person.objects.filter(pk=person.pk).exists()


def test_deleted_user_gets_mail(turnen, commit):
    head = club_head()
    person = member(turnen, first="Paula")
    user = user_of(person)
    user.is_active = False
    user.save()
    without_user = member(turnen, first="Otto")
    without_user.email = "otto@example.org"
    without_user.save()
    mail.outbox.clear()

    commit(deletion.delete_person, person, head, WISH)
    commit(deletion.delete_person, without_user, head, WISH)

    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == [user.email]
    assert "gelöscht" in message.subject
    assert "Hallo Paula" in message.body
    assert "auf Wunsch" in message.body
    html = message.alternatives[0][0]
    assert "auf Wunsch" in html


def test_deleted_mail_failure_keeps_deletion(turnen, commit, monkeypatch):
    head = club_head()
    person = member(turnen)
    user_of(person)

    def broken(*args, **kwargs):
        raise OSError("Mailserver nicht erreichbar")

    monkeypatch.setattr(deletion.mail, "send", broken)
    commit(deletion.delete_person, person, head, WISH)

    assert not Person.objects.filter(pk=person.pk).exists()


def test_run_deletes_due_only(turnen, commit):
    today_due = left(turnen, first="Ada")
    overdue = left(turnen, first="Ben")
    later = left(turnen, first="Cem")
    carried_again = left(turnen, first="Dana")
    unmarked = left(turnen, first="Emil")
    due(today_due, TODAY)
    due(overdue, TODAY - timedelta(days=3))
    due(later, TODAY + timedelta(days=1))
    due(carried_again, TODAY)
    # Wieder eingetreten, der Tageslauf hat die Vormerkung noch nicht aufgehoben: nicht löschen.
    ClubMembership.objects.filter(person=carried_again).update(left_on=None)

    assert commit(deletion.run, TODAY) == 2

    remaining = set(Person.objects.values_list("pk", flat=True))
    assert today_due.pk not in remaining and overdue.pk not in remaining
    assert {later.pk, carried_again.pk, unmarked.pk} <= remaining


def test_run_waits_for_notice(turnen, commit):
    """Wer einen Empfänger hat, aber die Nachricht noch nicht bekommen hat, bleibt."""
    with_user = left(turnen, first="Ada")
    user_of(with_user)
    with_email = left(turnen, first="Ben")
    with_email.email = "ben@example.org"
    with_email.save()
    represented = left(turnen, first="Cem")
    parent = member(first="Paula")
    user_of(parent)
    represent(parent, represented)
    nobody = left(turnen, first="Dana")
    informed = left(turnen, first="Emil")
    user_of(informed)
    for person in (with_user, with_email, represented, nobody):
        due(person, notice=False)
    due(informed)

    assert commit(deletion.run, TODAY) == 2

    remaining = set(Person.objects.values_list("pk", flat=True))
    assert {with_user.pk, with_email.pk, represented.pk} <= remaining
    assert nobody.pk not in remaining and informed.pk not in remaining


def test_run_one_rechecks_notice(turnen, commit):
    person = left(turnen, first="Ada")
    user_of(person)
    due(person, notice=False)

    assert deletion._run_one(person.pk, TODAY) is False
    assert Person.objects.filter(pk=person.pk).exists()


def test_run_respects_hold(turnen, commit):
    """Abrechnung am 15.03. freigegeben, Person seit Januar fällig: Löschung erst ab 01.05."""
    approved = left(turnen, first="Ada")
    claim(approved, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC))
    submitted = left(turnen, first="Ben")
    claim(submitted, ClaimStatus.SUBMITTED)
    returned = left(turnen, first="Cem")
    claim(returned, ClaimStatus.RETURNED, datetime(2026, 3, 15, 10, tzinfo=UTC))
    for person in (approved, submitted, returned):
        due(person, date(2026, 1, 20))

    assert commit(deletion.run, date(2026, 4, 30)) == 1
    assert not Person.objects.filter(pk=returned.pk).exists()
    assert Person.objects.filter(pk=approved.pk).exists()

    assert commit(deletion.run, date(2026, 5, 1)) == 1
    assert not Person.objects.filter(pk=approved.pk).exists()
    assert Person.objects.filter(pk=submitted.pk).exists()


def test_hold_blocks_request(turnen):
    person = member(turnen)
    claim(person, ClaimStatus.SUBMITTED)

    with pytest.raises(deletion.DeletionBlocked) as error:
        deletion.delete_person(person, club_head(), WISH)

    assert str(error.value) == "Löschung wartet auf Freigabe einer Abrechnung."
    assert Person.objects.filter(pk=person.pk).exists()


def test_own_person_never_deleted(turnen):
    head = club_head()

    with pytest.raises(deletion.DeletionBlocked):
        deletion.delete_person(head.person, head, WISH)

    assert Person.objects.filter(pk=head.person_id).exists()


def test_last_admin_never_deleted(turnen, commit, caplog):
    admin = make_user("admin@example.org", RoleKind.CLUB_ADMIN, first_name="Alex")
    head = club_head()
    other = left(turnen, first="Ben")
    due(admin.person, TODAY - timedelta(days=1))
    due(other, TODAY)

    with pytest.raises(deletion.DeletionBlocked):
        deletion.delete_person(admin.person, head, WISH)
    # Im automatischen Lauf übersprungen, der Lauf geht weiter.
    with caplog.at_level(logging.INFO, logger="portal.privacy.deletion"):
        assert commit(deletion.run, TODAY) == 1

    assert Person.objects.filter(pk=admin.person_id).exists()
    assert not Person.objects.filter(pk=other.pk).exists()

    # Mit einem zweiten Vereinsadministrator ist er nicht mehr der letzte.
    make_user("admin2@example.org", RoleKind.CLUB_ADMIN, first_name="Bea")
    commit(deletion.delete_person, admin.person, head, WISH)
    assert not Person.objects.filter(pk=admin.person_id).exists()


def test_run_continues_after_error(turnen, commit, monkeypatch, caplog):
    broken = left(turnen, first="Ada")
    fine = left(turnen, first="Ben")
    due(broken)
    due(fine)
    original = deletion.delete_person

    def flaky(person, by, reason, **kwargs):
        if person.pk == broken.pk:
            raise RuntimeError("kaputt")
        return original(person, by, reason, **kwargs)

    monkeypatch.setattr(deletion, "delete_person", flaky)
    with caplog.at_level(logging.ERROR, logger="portal.privacy.deletion"):
        assert commit(deletion.run, TODAY) == 1

    assert Person.objects.filter(pk=broken.pk).exists()
    assert not Person.objects.filter(pk=fine.pk).exists()
    assert any(record.levelno == logging.ERROR for record in caplog.records)


def test_daily_job_runs_deletion_after_refresh(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(lifecycle, "refresh", lambda *a, **k: calls.append("refresh"))
    monkeypatch.setattr(deletion, "run", lambda *a, **k: calls.append("run"))

    jobs.daily()

    assert calls == ["refresh", "run"]


def test_csv_import_does_not_recreate_left_person(turnen):
    """Der Import kennt keine Spalte für den Austritt: Neue Personen entstehen nie als ausgetreten, eine Spalte
    „Austritt“ wird nicht zugeordnet. Bestehende Ausgetretene bekommen keine neue Mitgliedschaft."""
    assert not any("left" in key for key, _label in csv_import.targets())
    headers = ["Vorname", "Nachname", "Geburtsdatum", "Austritt", "Abteilungen"]
    assert "Austritt" not in [headers[index] for index in csv_import.suggest_mapping(headers)]

    gone = member(turnen, first="Ada", left=date(2026, 1, 31))
    gone.birth_date = date(2000, 1, 1)
    gone.save()
    mapping = csv_import.suggest_mapping(headers)
    rows = [
        ["Ada", "Muster", "01.01.2000", "31.01.2026", "Turnen"],
        ["Neu", "Muster", "02.02.2002", "31.01.2026", "Turnen"],
    ]
    plan = csv_import.plan_import(headers, rows, mapping)
    csv_import.apply_import(plan, None)

    assert [message for _number, message in plan.errors] == ["Ada Muster ist am 31.01.2026 aus dem Verein ausgetreten."]
    assert ClubMembership.objects.get(person=gone).left_on == date(2026, 1, 31)
    created = Person.objects.get(first_name="Neu")
    assert ClubMembership.objects.get(person=created).left_on is None


def test_preview_lists_warnings(turnen, django_assert_max_num_queries):
    person = member(turnen, first="Paula")
    user_of(person)
    role(person, RoleKind.TRAINER, turnen)
    child = member(turnen, first="Kim")
    represent(person, child)
    fixed_schedule(person, turnen, title="Kinderturnen")
    event = event_of(turnen)
    Participation.objects.create(occurrence=occurrence(event), person=person)
    Participation.objects.create(occurrence=occurrence(event, days=14), person=person)
    claim(person, ClaimStatus.APPROVED, datetime(2026, 3, 15, 10, tzinfo=UTC))
    proof_with_file(person)

    with django_assert_max_num_queries(20):
        preview = deletion.preview(person, today=date(2026, 4, 1))

    assert preview.has_user
    assert preview.counts["Teilnahmen"] == 2
    assert preview.counts["Abrechnungen"] == 1
    assert preview.counts["Nachweise"] == 1
    assert preview.counts["Rollen"] == 1
    assert preview.counts["Mitgliedschaften"] == 2
    assert preview.active_membership
    assert preview.roles == ["Übungsleiter (Turnen)"]
    assert len(preview.schedules) == 1 and preview.schedules[0].startswith("Kinderturnen")
    assert preview.represented == [child.display_name]
    assert preview.hold == holds.Hold(until=date(2026, 4, 30), text="wartet bis 30.04.2026 (Abrechnung)")
    assert preview.has_warnings


def test_preview_query_count_is_fixed(turnen):
    person = member(turnen, first="Paula")

    with CaptureQueriesContext(connection) as few:
        deletion.preview(person, today=TODAY)
    for index, kind in enumerate((RoleKind.TRAINER, RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN)):
        represent(person, member(turnen, first=f"Kind{index}"))
        fixed_schedule(person, turnen, title=f"Gruppe {index}")
        role(person, kind, turnen)
    with CaptureQueriesContext(connection) as many:
        preview = deletion.preview(person, today=TODAY)

    assert len(many) == len(few)
    assert len(preview.represented) == 3 and len(preview.schedules) == 3


def test_preview_without_warnings(turnen):
    person = left(turnen)

    preview = deletion.preview(person, today=TODAY)

    assert not preview.has_user
    assert not preview.active_membership
    assert preview.roles == [] and preview.schedules == [] and preview.represented == []
    assert preview.hold is None
    assert not preview.has_warnings


def test_blocked_reason(turnen):
    head = club_head()
    person = member(turnen)

    assert deletion.blocked_reason(person, head, TODAY) is None
    assert deletion.blocked_reason(head.person, head, TODAY) == "Du kannst deine eigene Person nicht löschen."


def test_delete_promotes_waitlist(turnen, django_capture_on_commit_callbacks):
    """Voller Termin mit Warteliste: Wird eine angemeldete Person gelöscht, rückt der Erste nach; der Haken
    (Benachrichtigung) läuft erst nach dem Commit."""
    saved = hooks.snapshot()
    hooks.clear()
    promoted: list[int] = []
    hooks.connect("promoted", lambda participation, **kwargs: promoted.append(participation.pk))
    try:
        head = club_head()
        event = event_of(turnen)
        event.capacity = 1
        event.save()
        occ = occurrence(event)
        gone = member(turnen, first="Paula")
        participation(occ, gone, status=ParticipationStatus.REGISTERED)
        first = participation(occ, member(turnen, first="Ben"), status=ParticipationStatus.WAITLIST)
        second = participation(occ, member(turnen, first="Cem"), status=ParticipationStatus.WAITLIST)

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            deletion.delete_person(gone, head, WISH)

        first.refresh_from_db()
        second.refresh_from_db()
        assert first.status == ParticipationStatus.REGISTERED
        assert second.status == ParticipationStatus.WAITLIST
        assert promoted == []
        for callback in callbacks:
            callback()
        assert promoted == [first.pk]
    finally:
        hooks.restore(saved)


def test_representation_end_logged_for_represented(turnen, commit):
    head = club_head()
    person = member(turnen, first="Paula")
    child = member(turnen, first="Kim")
    represent(person, child)

    commit(deletion.delete_person, person, head, WISH)

    entry = AuditEntry.objects.get(person_id=child.pk, action="representation_end")
    assert entry.summary == "Vertretung beendet (Vertreter gelöscht)"
    assert entry.area == Area.PRIVACY
    assert "Paula" not in entry.summary and not entry.changes


def test_run_sends_mail_with_reason(turnen, commit):
    person = left(turnen, first="Ada")
    user = user_of(person)
    due(person)
    mail.outbox.clear()

    assert commit(deletion.run, TODAY) == 1

    [message] = mail.outbox
    assert message.to == [user.email]
    assert "3 Monate nach Wegfall des Grundes für die Speicherung" in message.body
    assert "3 Monate nach Wegfall des Grundes für die Speicherung" in message.alternatives[0][0]


def test_delete_already_deleted_person(turnen):
    person = left(turnen)
    head = club_head()
    Person.objects.filter(pk=person.pk).delete()

    with pytest.raises(deletion.AlreadyDeleted):
        deletion.delete_person(person, head, WISH)


# Bestellungen im Shop


def shop_order(person, *, by=None, single=False) -> Order:
    shirt = shop_factories.product(turnen_of(person), partner="Sporthaus Beispiel", single_order_allowed=single)
    round_ = None if single else shop_factories.order_round(shirt.department, shirt)
    order = shop_factories.make_order(shirt, person, round_)
    order.created_by = by
    order.save(update_fields=["created_by"])
    return order


def turnen_of(person):
    membership = DepartmentMembership.objects.filter(person=person).select_related("department").first()
    return membership.department if membership else None


def close(order: Order) -> Order:
    now = timezone.now()
    Order.objects.filter(pk=order.pk).update(confirmed_at=now, confirmed_total=Decimal("40"), paid_at=now)
    order.shipments.update(ordered_at=now, delivered_at=now, handed_out_at=now)
    return order


def test_deletion_removes_orders(turnen, commit):
    holds.register_hold(holds.shop_holds)
    person = left(turnen, first="Paula")
    head = club_head()
    done = close(shop_order(person))
    Shipment.objects.create(
        order=done,
        partner="Taschenladen",
        ordered_at=timezone.now(),
        delivered_at=timezone.now(),
        handed_out_at=timezone.now(),
    )
    gone = shop_order(person, single=True)
    Order.objects.filter(pk=gone.pk).update(cancelled_at=timezone.now())
    other = shop_order(member(turnen, first="Otto"))

    assert deletion.preview(person, today=TODAY).counts["Bestellungen"] == 2
    commit(deletion.delete_person, person, head, WISH)

    assert list(Order.objects.values_list("pk", flat=True)) == [other.pk]
    assert set(OrderLine.objects.values_list("order_id", flat=True)) == {other.pk}
    assert set(Shipment.objects.values_list("order_id", flat=True)) == {other.pk}
    assert Product.objects.count() == 3  # Produkte bleiben


def test_open_order_blocks_deletion(turnen):
    holds.register_hold(holds.shop_holds)
    person = left(turnen)
    shop_order(person)

    with pytest.raises(deletion.DeletionBlocked) as error:
        deletion.delete_person(person, club_head(), WISH)

    assert str(error.value) == "Löschung wartet (offene Bestellung)."
    assert Order.objects.filter(person=person).exists()


def test_created_by_user_deleted_keeps_order(turnen, commit):
    """Wer für eine andere Person bestellt hat, nimmt deren Bestellung beim Löschen nicht mit."""
    holds.register_hold(holds.shop_holds)
    parent = left(turnen, first="Pia")
    parent_user = user_of(parent)
    child = member(turnen, first="Kim")
    represent(parent, child)
    order = shop_order(child, by=parent_user)

    commit(deletion.delete_person, parent, club_head(), WISH)

    order.refresh_from_db()
    assert order.person_id == child.pk
    assert order.created_by_id is None
    assert order.lines.count() == 1 and order.shipments.count() == 1


def test_shop_protocol_forgotten_with_person(turnen, commit):
    """Einträge des Shops tragen die betroffene Person und verschwinden mit ihr."""
    holds.register_hold(holds.shop_holds)
    person = left(turnen, first="Paula")
    head = club_head()
    order = shop_order(person)
    shop_services.cancel_order(order, by=head)
    assert AuditEntry.objects.filter(area=Area.SHOP, person_id=person.pk).exists()

    commit(deletion.delete_person, person, head, WISH)

    assert not AuditEntry.objects.filter(area=Area.SHOP, person_id=person.pk).exists()


def test_active_member_orders_never_deleted_by_jobs(turnen, commit):
    """Abgeschlossene Bestellungen aktiver Mitglieder bleiben, auch wenn alle Tagesjobs laufen."""
    holds.register_hold(holds.shop_holds)
    person = member(turnen, first="Paula")
    collective = close(shop_order(person))
    single = shop_order(person, single=True)
    close(single)
    cancelled = shop_order(person)
    Order.objects.filter(pk=cancelled.pk).update(cancelled_at=timezone.now())
    later = timezone.localdate() + timedelta(days=400)

    commit(jobs.daily)
    commit(shop_catalog.close_due_rounds_job)
    commit(lifecycle.refresh, later)
    commit(deletion.run, later)

    assert Person.objects.filter(pk=person.pk).exists()
    assert not DeletionSchedule.objects.filter(person=person).exists()
    assert set(Order.objects.filter(person=person).values_list("pk", flat=True)) == {
        collective.pk,
        single.pk,
        cancelled.pk,
    }
    assert OrderLine.objects.filter(order__person=person).count() == 3


def test_run_deletes_left_person_with_closed_orders_only(turnen, commit):
    """Abgeschlossene Bestellungen halten eine ausgetretene Person nicht: Der Lauf löscht sie samt Bestellungen."""
    holds.register_hold(holds.shop_holds)
    person = left(turnen, first="Paula")
    close(shop_order(person))
    close(shop_order(person, single=True))

    commit(lifecycle.refresh, TODAY)
    due_on = DeletionSchedule.objects.get(person=person).due_on
    assert commit(deletion.run, due_on) == 1

    assert not Person.objects.filter(pk=person.pk).exists()
    assert not Order.objects.exists() and not OrderLine.objects.exists() and not Shipment.objects.exists()
