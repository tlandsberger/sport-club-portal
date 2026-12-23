"""Neustart des Portals über Gunicorn (SIGHUP an den Hauptprozess), nur wenn es wirklich unter Gunicorn läuft."""

from __future__ import annotations

import signal

import pytest

from portal.core import restart

pytestmark = pytest.mark.django_db


class ImmediateTimer:
    """Ersetzt ``threading.Timer``: führt sofort aus."""

    def __init__(self, interval, function, args=None, kwargs=None):
        self.function, self.args = function, args or ()

    def start(self):
        self.function(*self.args)

    daemon = True


@pytest.fixture
def kills(monkeypatch):
    sent = []
    monkeypatch.setattr(restart.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr(restart.threading, "Timer", ImmediateTimer)
    return sent


def test_sighup_to_master_after_commit(monkeypatch, kills, django_capture_on_commit_callbacks):
    monkeypatch.setenv(restart.MASTER_PID_ENV, "4242")
    monkeypatch.setattr(restart.os, "getppid", lambda: 4242)
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        assert restart.request_restart() is True
    assert kills == []  # erst nach dem Commit
    for callback in callbacks:
        callback()
    assert kills == [(4242, signal.SIGHUP)]


def test_no_gunicorn_no_signal(monkeypatch, kills, django_capture_on_commit_callbacks):
    monkeypatch.delenv(restart.MASTER_PID_ENV, raising=False)
    with django_capture_on_commit_callbacks(execute=True):
        assert restart.request_restart() is False
    assert kills == []


@pytest.mark.parametrize("value", ["", "abc", "0", "-5", "4243", "1"])
def test_foreign_or_invalid_pid_is_ignored(monkeypatch, kills, django_capture_on_commit_callbacks, value):
    """Nur der eigene Elternprozess (Gunicorn-Hauptprozess) bekommt das Signal, nie eine fremde PID."""
    monkeypatch.setenv(restart.MASTER_PID_ENV, value)
    monkeypatch.setattr(restart.os, "getppid", lambda: 4242)
    with django_capture_on_commit_callbacks(execute=True):
        assert restart.request_restart() is False
    assert kills == []


def test_signal_error_is_logged(monkeypatch, caplog, django_capture_on_commit_callbacks):
    monkeypatch.setenv(restart.MASTER_PID_ENV, "4242")
    monkeypatch.setattr(restart.os, "getppid", lambda: 4242)
    monkeypatch.setattr(restart.threading, "Timer", ImmediateTimer)

    def fail(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(restart.os, "kill", fail)
    with django_capture_on_commit_callbacks(execute=True):
        assert restart.request_restart() is True
    assert "Neustart" in caplog.text


def test_master_as_pid_1(monkeypatch, kills, django_capture_on_commit_callbacks):
    """Im Image startet ``docker-entrypoint.sh`` Gunicorn mit ``exec``: Der Hauptprozess ist PID 1."""
    monkeypatch.setenv(restart.MASTER_PID_ENV, "1")
    monkeypatch.setattr(restart.os, "getppid", lambda: 1)
    with django_capture_on_commit_callbacks(execute=True):
        assert restart.request_restart() is True
    assert kills == [(1, signal.SIGHUP)]
