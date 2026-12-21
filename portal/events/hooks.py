"""Haken der Veranstaltungen: Fachlogik meldet Ereignisse, andere Module hören mit.

Namen: ``cancelled``, ``uncancelled`` (``occurrence``, ``by``), ``changed`` (zusätzlich ``fields``), ``promoted``
(``participation``: von der Warteliste nachgerückt), ``off_target`` (``participation``, ``by``: Anmeldung außerhalb der
Zielgruppe bei „Empfehlung“), ``handed_over`` (``participation`` der neuen Person, ``previous_person``, ``by``:
übertragen oder vertreten), ``trainer_missing`` (``occurrence``, ``by``: vor dem Termin der letzte abrechnungsrelevante
Übungsleiter ausgetragen), ``function_changed`` (``participation``, ``by``, ``action``: „assigned“ oder „removed“, wenn
jemand anderes die Person einteilt oder austrägt; erst nach dem Commit), ``closures_changed`` (``cancelled`` und
``restored`` als Listen aus (Termin, Name des Eintrags, Name des Zeitraums), ``by``: ein gebündelter Haken je
Abgleich mit Ferien und
Feiertagen statt ``cancelled``/``uncancelled``; erst nach dem Commit). Ohne Registrierung passiert nichts; ein Fehler
in einem Callback wird nicht abgefangen.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_callbacks: dict[str, list[Callable[..., Any]]] = {}


def connect(name: str, callback: Callable[..., Any]) -> None:
    """Callback für ``name`` anmelden (in ``AppConfig.ready``); doppeltes Anmelden zählt einmal."""
    callbacks = _callbacks.setdefault(name, [])
    if callback not in callbacks:
        callbacks.append(callback)


def emit(name: str, **kwargs: Any) -> None:
    """Alle Callbacks zu ``name`` in Reihenfolge der Anmeldung aufrufen."""
    for callback in list(_callbacks.get(name, [])):
        callback(**kwargs)


def snapshot() -> dict[str, list[Callable[..., Any]]]:
    """Stand der Anmeldungen, für Tests."""
    return {name: list(callbacks) for name, callbacks in _callbacks.items()}


def clear() -> None:
    _callbacks.clear()


def restore(saved: dict[str, list[Callable[..., Any]]]) -> None:
    _callbacks.clear()
    _callbacks.update({name: list(callbacks) for name, callbacks in saved.items()})
