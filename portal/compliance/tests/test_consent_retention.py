"""Aufbewahrung der Einwilligungen (Spec 5.7): abgelöste Einträge 3 Jahre nach der Ablösung, der Stand bleibt."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from django.utils import timezone

from portal.compliance import catalog, consents, retention
from portal.compliance.models import ConsentRecord
from portal.core.models import AuditEntry

from .test_consents import TEXT, consent, grown

pytestmark = pytest.mark.django_db


def moment(day: date, hour: int = 12) -> datetime:
    """Uhrzeit (Ortszeit) des Tages."""
    return timezone.make_aware(datetime(day.year, day.month, day.day, hour), timezone.get_default_timezone())


def entry(person, made, day, granted=True, version=None, hour=12):
    return ConsentRecord.objects.create(
        person=person,
        version=version or catalog.current_version(made),
        granted=granted,
        recorded_at=moment(day, hour),
        recorded_by_name="Theo",
    )


def exists(row) -> bool:
    return ConsentRecord.objects.filter(pk=row.pk).exists()


def test_retention_keeps_latest():
    """Ja → Nein → Ja: nach 3 Jahren gehen nur die beiden älteren."""
    made = consent()
    person, _ = grown()
    other, _ = grown(first="Bea")
    first = entry(person, made, date(2026, 1, 10))
    withdrawn = entry(person, made, date(2026, 2, 1), granted=False)
    again = entry(person, made, date(2026, 3, 1))
    single = entry(other, made, date(2026, 1, 10))
    assert retention.run(date(2029, 1, 31))["consents"] == 0
    assert retention.run(date(2029, 2, 1))["consents"] == 1
    assert not exists(first) and exists(withdrawn)
    assert retention.run(date(2029, 3, 1))["consents"] == 1
    assert not exists(withdrawn)
    assert retention.run(date(2099, 1, 1))["consents"] == 0
    assert exists(again) and exists(single)


def test_withdrawn_entries_three_years():
    made = consent()
    person, _ = grown()
    old = entry(person, made, date(2026, 3, 15))
    entry(person, made, date(2026, 4, 1), granted=False)
    assert retention.run(date(2029, 3, 31))["consents"] == 0
    assert exists(old)
    result = retention.run(date(2029, 4, 1))
    assert result == {"declarations": 0, "proofs": 0, "police_notes": 0, "consents": 1}
    assert not exists(old)
    log = AuditEntry.objects.get(action="retention_delete")
    assert log.person_id == person.pk and log.actor_id is None
    assert log.summary == "Aufbewahrungsfrist abgelaufen: 1 Einwilligungseintrag gelöscht"
    assert not log.changes


def test_latest_kept_even_if_declined():
    made = consent()
    person, _ = grown()
    first = entry(person, made, date(2026, 1, 10))
    second = entry(person, made, date(2026, 2, 10))
    declined = entry(person, made, date(2026, 3, 10), granted=False)
    assert retention.run(date(2099, 1, 1))["consents"] == 2
    assert not exists(first) and not exists(second) and exists(declined)
    assert "2 Einwilligungseinträge gelöscht" in AuditEntry.objects.get(action="retention_delete").summary


def test_superseded_per_template():
    """Ein jüngerer Eintrag zu einer anderen Vorlage löst nichts ab."""
    photos, video = consent(), consent(name="Video")
    person, _ = grown()
    kept = entry(person, photos, date(2026, 1, 10))
    other = entry(person, video, date(2026, 2, 10))
    assert retention.run(date(2099, 1, 1))["consents"] == 0
    assert exists(kept) and exists(other)


def test_old_version_latest_kept_until_newer_entry():
    """„Inhalt geändert“ löst allein nichts ab, erst ein neuer Eintrag."""
    made = consent()
    person, _ = grown()
    old = entry(person, made, date(2026, 1, 10))
    catalog.add_version(made, TEXT + " neu", True, None)
    assert retention.run(date(2099, 1, 1))["consents"] == 0
    new = entry(person, made, date(2027, 5, 1))
    assert retention.run(date(2030, 4, 30))["consents"] == 0
    assert retention.run(date(2030, 5, 1))["consents"] == 1
    assert not exists(old) and exists(new)


def test_current_state_kept_despite_younger_entry_on_old_version():
    """Steht nach dem gültigen Eintrag noch einer auf einer überholten Version, bleibt der Stand trotzdem."""
    made = consent()
    person, _ = grown()
    old_version = catalog.current_version(made)
    catalog.add_version(made, TEXT + " neu", True, None)
    standing = entry(person, made, date(2026, 5, 1), hour=12)
    later = entry(person, made, date(2026, 5, 1), version=old_version, hour=13)
    assert retention.run(date(2099, 1, 1))["consents"] == 0
    assert exists(standing) and exists(later)
    assert consents.current([person.pk], [made])[(person.pk, made.pk)].pk == standing.pk


def test_consent_retention_uses_local_date_and_leap_day(monkeypatch):
    made = consent()
    person, _ = grown()
    old = entry(person, made, date(2028, 1, 10))
    # 28.02.2028 23:30 UTC = 29.02.2028 00:30 Uhr Ortszeit: abgelöst am 29.02., fällig am 28.02.2031.
    new = entry(person, made, date(2028, 3, 1))
    ConsentRecord.objects.filter(pk=new.pk).update(recorded_at=datetime(2028, 2, 28, 23, 30, tzinfo=UTC))
    assert retention.run(date(2031, 2, 27))["consents"] == 0
    monkeypatch.setattr(timezone, "now", lambda: datetime(2031, 2, 27, 23, 30, tzinfo=UTC))
    assert retention.run()["consents"] == 1
    assert not exists(old) and exists(new)


def test_withdrawal_stays_withdrawal_after_the_grant_is_deleted(monkeypatch):
    """Ruling R10: Das gelöschte Ja macht aus dem Widerruf keine Ablehnung."""
    now = [moment(date(2026, 3, 15))]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    made = consent()
    person, user = grown()
    consents.answer(person, made, True, user, read_version=1)
    now[0] = moment(date(2026, 4, 1))
    consents.answer(person, made, False, user, read_version=1)
    now[0] = moment(date(2029, 4, 1))

    assert retention.run(date(2029, 4, 1))["consents"] == 1
    assert [row.label for row in consents.history(person, [made])[made.pk]] == ["widerrufen"]
    assert [item.label for item in consents.my_consents(person)] == ["widerrufen"]


def test_superseding_date_is_local():
    """31.03. 23:30 UTC ist in Ortszeit der 01.04.: erst drei Jahre danach wird gelöscht."""
    made = consent()
    person, _ = grown()
    old = entry(person, made, date(2026, 3, 15))
    successor = entry(person, made, date(2026, 4, 1))
    ConsentRecord.objects.filter(pk=successor.pk).update(recorded_at=datetime(2026, 3, 31, 23, 30, tzinfo=UTC))
    assert retention.run(date(2029, 3, 31))["consents"] == 0
    assert exists(old)
    assert retention.run(date(2029, 4, 1))["consents"] == 1
    assert not exists(old)
