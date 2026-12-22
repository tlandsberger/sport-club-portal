"""Bausteine für die Tests der Erklärungen und Nachweise."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _usage_checks():
    """Angemeldete Prüfungen „hat diese Version Antworten?“ je Test zurücksetzen."""
    from portal.compliance import catalog

    saved = catalog.snapshot_usage()
    yield
    catalog.restore_usage(saved)


@pytest.fixture(autouse=True)
def _answer_sources():
    """Angemeldete Stände der Antworten je Test wiederherstellen."""
    from portal.compliance import status

    saved = status.snapshot_answers()
    yield
    status.restore_answers(saved)
