import pytest


@pytest.fixture(autouse=True)
def _isolated_hooks():
    """Registrierte Callbacks je Test zurücksetzen."""
    from portal.events import hooks

    saved = hooks.snapshot()
    hooks.clear()
    yield
    hooks.restore(saved)
