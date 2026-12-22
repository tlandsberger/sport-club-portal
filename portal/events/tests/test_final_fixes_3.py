"""Fix-Welle nach der Gesamtprüfung von Etappe 3: Die Sperre wird in derselben Transaktion geprüft, die schreibt
(SQLite ``IMMEDIATE``), damit kein Einreichen zwischen Prüfen und Schreiben durchrutscht."""

import pytest
from django.db import connection

from portal.events import locks, trainers

from .factories import event_of, function_of, occurrence, participation, trainer

pytestmark = pytest.mark.django_db


def billable(department, name="Trainer"):
    function = function_of(department, name=name)
    function.is_billable = True
    function.save()
    return function


@pytest.fixture
def depths():
    """Angemeldete Sperre, die nie greift, aber die Tiefe der Transaktionen bei jeder Prüfung festhält."""
    seen: list[int] = []

    def check(row):
        seen.append(len(connection.atomic_blocks))
        return None

    locks.register_lock(check)
    return seen


def _inside(seen: list[int], baseline: int) -> bool:
    return bool(seen) and min(seen) > baseline


def test_hours_lock_checked_inside_transaction(turnen, depths):
    theo = trainer(turnen)
    function = billable(turnen)
    row = participation(occurrence(event_of(turnen), days=-1), theo.person, function=function)
    baseline = len(connection.atomic_blocks)

    trainers.confirm(row, 60, by=theo)
    assert _inside(depths, baseline), depths
    depths.clear()
    trainers.adjust_minutes(row, 45, by=theo)
    assert _inside(depths, baseline), depths
    depths.clear()
    trainers.unconfirm(row, by=theo)
    assert _inside(depths, baseline), depths


def test_withdraw_and_transfer_lock_checked_inside_transaction(turnen, depths):
    theo, ole = trainer(turnen), trainer(turnen, first="Ole")
    function = function_of(turnen)
    upcoming = occurrence(event_of(turnen))
    row = trainers.set_function(upcoming, theo.person, function, theo)
    baseline = len(connection.atomic_blocks)

    depths.clear()
    moved = trainers.hand_over(row, ole.person, theo)
    assert _inside(depths, baseline), depths
    depths.clear()
    trainers.withdraw(moved, ole)
    assert _inside(depths, baseline), depths


def test_lock_appearing_before_write_is_respected(turnen, monkeypatch):
    """Greift die Sperre erst in der schreibenden Transaktion, bleibt die Bestätigung unverändert."""
    theo = trainer(turnen)
    function = billable(turnen)
    row = participation(occurrence(event_of(turnen), days=-1), theo.person, function=function)
    trainers.confirm(row, 60, by=theo)
    baseline = len(connection.atomic_blocks)
    locks.register_lock(lambda item: "Monat eingereicht" if len(connection.atomic_blocks) > baseline else None)
    with pytest.raises(trainers.TrainerError, match="Monat eingereicht"):
        trainers.unconfirm(row, by=theo)
    row.refresh_from_db()
    assert row.confirmed_at is not None and row.minutes == 60
