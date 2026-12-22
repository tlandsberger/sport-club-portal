import pytest


@pytest.fixture(autouse=True)
def _isolated_hooks():
    """Registrierte Callbacks, Sperren und Prüfungen für Funktionen je Test zurücksetzen."""
    from portal.events import hooks, locks, trainers

    saved = hooks.snapshot()
    saved_locks = locks.snapshot()
    saved_checks = trainers.snapshot_function_checks()
    hooks.clear()
    locks.clear()
    trainers.clear_function_checks()
    yield
    hooks.restore(saved)
    locks.restore(saved_locks)
    trainers.restore_function_checks(saved_checks)
