"""Eigene Änderungen an Mitgliedschaften kennzeichnen: Die Mitgliedschaft ändert Personen nur über
``people.services``; was sie dort selbst auslöst, ignoriert ihr Empfänger (``sync.on_membership_change``)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_own: ContextVar[bool] = ContextVar("membership_own_changes", default=False)


@contextmanager
def own_changes() -> Iterator[None]:
    """Um Aufrufe von ``people.services`` aus der Mitgliedschaft (auch als Dekorator ``@own_changes()``)."""
    token = _own.set(True)
    try:
        yield
    finally:
        _own.reset(token)


def is_own() -> bool:
    return _own.get()
