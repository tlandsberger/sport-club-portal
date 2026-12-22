"""Aufbewahrung: nächtlicher Löschjob für Erklärungen und Nachweise (Spec 5.7)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from portal.compliance import audience, proofs, retention
from portal.compliance.models import Cycle, Declaration, Feature, Proof, ProofReview, ProofStatus, TrainerActivity
from portal.compliance.retention import add_years
from portal.core.models import AuditEntry
from portal.people.models import RoleAssignment

from .test_declarations import leader, template, trainer
from .test_police_certificate import police
from .test_proofs import files, proof_template, upload, user_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def moment(day: date) -> datetime:
    """Mittag Ortszeit des Tages."""
    return timezone.make_aware(datetime(day.year, day.month, day.day, 12), timezone.get_default_timezone())


def declaration(person, made, given_on, year=None):
    return Declaration.objects.create(
        person=person, version=made.versions.get(), year=year, given_at=moment(given_on), given_by_name="Theo"
    )


def proof(person, made, status=ProofStatus.ACCEPTED, issued_on=date(2026, 1, 10), valid_until=None, **extra):
    return Proof.objects.create(
        person=person,
        version=made.versions.get(),
        issued_on=issued_on,
        valid_until=valid_until,
        status=status,
        submitted_at=moment(issued_on),
        **extra,
    )


def end_activity(person, last_day):
    """Person ist kein Übungsleiter mehr; zuletzt am ``last_day``."""
    RoleAssignment.objects.filter(person=person).delete()
    TrainerActivity.objects.update_or_create(person=person, defaults={"last_active_on": last_day})


def exists(row) -> bool:
    return type(row).objects.filter(pk=row.pk).exists()


def test_allowance_kept_ten_years(turnen):
    made = template(turnen, "Pauschale", Cycle.YEARLY, Feature.TRAINER_ALLOWANCE)
    person = trainer(turnen)
    row = declaration(person, made, date(2026, 3, 1), year=2026)
    # Auch ohne Tätigkeit seit Langem: die Pauschale bleibt 10 Jahre nach Ende des Bezugsjahres.
    end_activity(person, date(2026, 3, 1))
    assert retention.run(date(2036, 12, 31))["declarations"] == 0
    assert exists(row)
    assert retention.run(date(2037, 1, 1))["declarations"] == 1
    assert not exists(row)


def test_other_declarations_three_years_after_end_or_replacement(turnen):
    made = template(turnen)
    person = trainer(turnen)
    old = declaration(person, made, date(2026, 2, 1))
    version = made.versions.get()
    version.pk = None
    version.number = 2
    version.save()
    new = Declaration.objects.create(
        person=person, version=version, given_at=moment(date(2027, 5, 10)), given_by_name="Theo"
    )
    # Abgelöst am 10.05.2027: die alte Abgabe bleibt bis 09.05.2030, die neue, solange die Person aktiv ist.
    assert retention.run(date(2030, 5, 9))["declarations"] == 0
    assert retention.run(date(2030, 5, 10))["declarations"] == 1
    assert not exists(old) and exists(new)
    assert retention.run(date(2040, 1, 1))["declarations"] == 0
    # Tätigkeitsende 29.02.2032: drei Jahre später ist der 28.02.2035.
    end_activity(person, date(2032, 2, 29))
    assert retention.run(date(2035, 2, 27))["declarations"] == 0
    assert retention.run(date(2035, 2, 28))["declarations"] == 1
    assert not exists(new)


def test_declaration_end_falls_back_to_latest_answer(turnen):
    """Nie festgehaltene Tätigkeit: das jüngste Antwortdatum der Person gilt als Tätigkeitsende."""
    made = template(turnen)
    person = trainer(turnen)
    row = declaration(person, made, date(2026, 2, 1))
    proof(person, proof_template(turnen), status=ProofStatus.SUBMITTED, issued_on=date(2026, 6, 1))
    RoleAssignment.objects.filter(person=person).delete()
    assert not TrainerActivity.objects.exists()
    assert retention.run(date(2029, 5, 31)) == {"declarations": 0, "proofs": 0, "police_notes": 0, "consents": 0}
    assert retention.run(date(2029, 6, 1)) == {"declarations": 1, "proofs": 1, "police_notes": 0, "consents": 0}
    assert not exists(row)


def test_expired_proof_three_years(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    row = proof(person, made, valid_until=date(2028, 1, 9))
    ProofReview.objects.create(proof=row, reviewer_name="Lea Muster", reviewed_at=moment(date(2026, 1, 11)))
    # Läuft ab, auch wenn die Person weiter Übungsleiter ist.
    assert retention.run(date(2031, 1, 8))["proofs"] == 0
    assert retention.run(date(2031, 1, 9))["proofs"] == 1
    assert not exists(row) and not ProofReview.objects.exists()


def test_unlimited_proof_after_activity_end(turnen):
    made = proof_template(turnen, validity=None)
    person = trainer(turnen)
    unlimited = proof(person, made)
    rejected = proof(person, made, status=ProofStatus.REJECTED, valid_until=date(2027, 1, 1), reject_reason="x")
    submitted = proof(person, made, status=ProofStatus.SUBMITTED, valid_until=date(2027, 1, 1))
    assert retention.run(date(2040, 1, 1))["proofs"] == 0
    end_activity(person, date(2030, 8, 31))
    assert retention.run(date(2033, 8, 30))["proofs"] == 0
    assert retention.run(date(2033, 8, 31))["proofs"] == 3
    assert not any(exists(row) for row in (unlimited, rejected, submitted))


def test_police_note_deleted_three_months_after_end(turnen):
    made = police()
    person = trainer(turnen)
    other = trainer(turnen, first="Tina")
    note = proof(person, made, police_seen_on=date(2026, 1, 12), valid_until=date(2031, 1, 9))
    kept = proof(other, made, police_seen_on=date(2026, 1, 12), valid_until=date(2031, 1, 9))
    # Rolle entzogen, keine Termine mehr: der Tagesjob hält den letzten Tag fest.
    audience.record_activity(date(2026, 11, 30))
    RoleAssignment.objects.filter(person=person).delete()
    audience.record_activity(date(2026, 12, 1))
    assert TrainerActivity.objects.get(person=person).last_active_on == date(2026, 11, 30)
    assert retention.run(date(2027, 2, 27))["police_notes"] == 0
    result = retention.run(date(2027, 2, 28))
    assert result == {"declarations": 0, "proofs": 0, "police_notes": 1, "consents": 0}
    assert not exists(note) and exists(kept)
    entry = AuditEntry.objects.get(action="retention_delete")
    assert entry.person_id == person.pk and entry.actor_id is None
    assert "1 Führungszeugnis-Vermerk" in entry.summary


def test_unconfirmed_police_note_deleted_three_months_after_end(turnen):
    """Ruling R18: auch ein eingereichter (ungeprüfter) Vermerk geht 3 Monate nach Tätigkeitsende."""
    made = police()
    person = trainer(turnen)
    submitted = proof(person, made, status=ProofStatus.SUBMITTED, valid_until=date(2031, 1, 9))
    end_activity(person, date(2026, 11, 30))
    assert retention.run(date(2027, 2, 27))["police_notes"] == 0
    assert retention.run(date(2027, 2, 28)) == {"declarations": 0, "proofs": 0, "police_notes": 1, "consents": 0}
    assert not exists(submitted)


def test_active_again_keeps_police_note(turnen):
    made = police()
    person = trainer(turnen)
    note = proof(person, made, police_seen_on=date(2026, 1, 12), valid_until=date(2031, 1, 9))
    # Früher einmal beendet, jetzt wieder Übungsleiter (Rolle vorhanden): der Vermerk bleibt.
    TrainerActivity.objects.create(person=person, last_active_on=date(2026, 3, 1))
    assert retention.run(date(2026, 12, 1))["police_notes"] == 0
    assert exists(note)
    assert not AuditEntry.objects.filter(action="retention_delete").exists()


def test_attachment_file_deleted(turnen, media, django_capture_on_commit_callbacks):
    made = proof_template(turnen, validity=12)
    person = trainer(turnen)
    issued = timezone.localdate() - timedelta(days=10)
    row = proofs.submit(person, made, issued, upload(), user_of(person))
    proofs.accept(row, leader(turnen))
    assert len(files(media)) == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert retention.run(add_years(row.valid_until, 3) - timedelta(days=1))["proofs"] == 0
    assert len(files(media)) == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert retention.run(add_years(row.valid_until, 3))["proofs"] == 1
    assert not exists(row) and not files(media)
    entry = AuditEntry.objects.get(action="retention_delete")
    assert "kurs.pdf" not in entry.summary and "1 Nachweis" in entry.summary


def test_retention_runs_after_record_activity():
    from portal.core import scheduler

    jobs = scheduler._daily
    assert retention.daily in jobs
    assert jobs.index(audience.record_activity) < jobs.index(retention.daily)


def test_retention_uses_local_date(turnen, monkeypatch):
    made = template(turnen, "Pauschale", Cycle.YEARLY, Feature.TRAINER_ALLOWANCE)
    person = trainer(turnen)
    declaration(person, made, date(2026, 3, 1), year=2026)
    # 31.12.2036 23:30 UTC = 01.01.2037 00:30 Uhr Ortszeit
    monkeypatch.setattr(timezone, "now", lambda: datetime(2036, 12, 31, 23, 30, tzinfo=UTC))
    assert retention.run()["declarations"] == 1


def test_rejected_proof_three_years_after_rejection(turnen):
    """Ruling R20: abgelehnt ⇒ 3 Jahre nach der Ablehnung, spätestens nach der Regel zum Tätigkeitsende."""
    made = proof_template(turnen)
    person = trainer(turnen)
    rejected = proof(
        person, made, status=ProofStatus.REJECTED, valid_until=date(2028, 1, 9), rejected_at=moment(date(2026, 2, 1))
    )
    legacy = proof(person, made, status=ProofStatus.REJECTED, valid_until=date(2028, 1, 9))
    # Person bleibt aktiv: die Ablehnung zählt, ohne Datum bleibt der Nachweis.
    assert retention.run(date(2029, 1, 31))["proofs"] == 0
    assert retention.run(date(2029, 2, 1))["proofs"] == 1
    assert not exists(rejected) and exists(legacy)
    # Endet die Tätigkeit früher, gilt das Tätigkeitsende, wenn es eher fällig ist.
    late = proof(
        person, made, status=ProofStatus.REJECTED, valid_until=date(2032, 1, 9), rejected_at=moment(date(2030, 6, 1))
    )
    end_activity(person, date(2029, 3, 1))
    assert retention.run(date(2032, 3, 1))["proofs"] == 2
    assert not exists(late) and not exists(legacy)


def test_reject_sets_rejected_at(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    row = proofs.submit(person, made, date(2026, 3, 15), None, user_of(person))
    proofs.reject(row, leader(turnen), "Unleserlich")
    row.refresh_from_db()
    assert row.rejected_at is not None
    assert timezone.localdate(row.rejected_at) == timezone.localdate()
