"""Mitgliedschaften wurden außerhalb der Mitgliedschaft geändert (Empfänger von
``people.services.register_membership_change``, in der Transaktion der Änderung):

- Abteilung: Ein laufender Vereinsaustritt stellt sie beim Zurücknehmen auf das neu gesetzte Ende wieder her.
- Verein: Wird der Austritt zurückgenommen oder auf später verlegt, laufen die vom täglichen Job beendeten
  SEPA-Mandate wieder."""

from __future__ import annotations

from datetime import date
from typing import Any

from portal.people.models import ClubMembership, DepartmentMembership

from . import changes, mandates, resignation


def on_membership_change(
    membership: ClubMembership | DepartmentMembership,
    old_left_on: date | None,
    new_left_on: date | None,
    by: Any,
    *,
    kind: str,
) -> None:
    if changes.is_own() or kind == "join":
        return
    if isinstance(membership, DepartmentMembership):
        resignation.follow_department_change(membership, None if kind == "undo" else new_left_on)
        return
    later = old_left_on is not None and new_left_on is not None and new_left_on > old_left_on
    if old_left_on is not None and (kind == "undo" or later):
        mandates.revive_ended_automatically(membership.person, old_left_on, by=by)
