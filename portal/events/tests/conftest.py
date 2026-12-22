import pytest


@pytest.fixture(autouse=True)
def _isolated_hooks():
    """Registrierte Callbacks und Sperren je Test zurücksetzen."""
    from portal.events import hooks, locks

    saved = hooks.snapshot()
    saved_locks = locks.snapshot()
    hooks.clear()
    locks.clear()
    yield
    hooks.restore(saved)
    locks.restore(saved_locks)
