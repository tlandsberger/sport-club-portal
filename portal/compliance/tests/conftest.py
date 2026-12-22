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
