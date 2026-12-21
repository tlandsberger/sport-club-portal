"""Fachlogik der Veranstaltungen: bisher die Kataloge (Arten und Funktionen)."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.forms import ModelForm

from portal.core import audit
from portal.core.models import Area

from .models import CatalogEntry, EventFunction, EventType


class InUseError(Exception):
    """Der Eintrag wird verwendet und lässt sich nur deaktivieren."""


def type_usage(event_type: EventType) -> int:
    """Zahl der Verwendungen einer Art. Es gibt noch keine Modelle, die Arten verwenden."""
    return 0


def function_usage(function: EventFunction) -> int:
    """Zahl der Verwendungen einer Funktion. Es gibt noch keine Modelle, die Funktionen verwenden."""
    return 0


def usage(entry: CatalogEntry) -> int:
    return function_usage(entry) if isinstance(entry, EventFunction) else type_usage(entry)  # type: ignore[arg-type]


def _key(entry: CatalogEntry) -> str:
    return "event_function" if isinstance(entry, EventFunction) else "event_type"


def _describe(entry: CatalogEntry) -> str:
    organizer = f"Abteilung {entry.department}" if entry.department else "Verein"
    return f"{entry._meta.verbose_name} „{entry}“ ({organizer})"


def snapshot(entry: CatalogEntry) -> dict[str, Any]:
    names = ["name", "is_active"]
    if isinstance(entry, EventFunction):
        names += ["event_types", "is_billable"]
    return audit.snapshot(entry, names)


@transaction.atomic
def save_entry(form: ModelForm, before: dict[str, Any], *, actor: Any) -> CatalogEntry:
    """Gültiges Formular speichern und protokollieren. ``before`` ist der ``snapshot`` vor der Prüfung des Formulars
    (die ändert die Instanz); beim Anlegen leer."""
    entry: CatalogEntry = form.save()
    after = snapshot(entry)
    changes = audit.diff(before, after, audit.labels_for(type(entry), after))
    if before and not changes:
        return entry
    if not before:
        action, verb = "create", "angelegt"
    elif before["is_active"] and not entry.is_active:
        action, verb = "deactivate", "deaktiviert"
    elif entry.is_active and not before["is_active"]:
        action, verb = "activate", "aktiviert"
    else:
        action, verb = "update", "geändert"
    audit.log(Area.EVENTS, f"{_key(entry)}_{action}", f"{_describe(entry)} {verb}", actor=actor, changes=changes)
    return entry


@transaction.atomic
def delete_entry(entry: CatalogEntry, *, actor: Any) -> None:
    """Nur unbenutzte Einträge löschen, sonst ``InUseError``."""
    if usage(entry):
        raise InUseError(f"„{entry}“ wird verwendet. Du kannst den Eintrag nur deaktivieren.")
    action, text = f"{_key(entry)}_delete", f"{_describe(entry)} gelöscht"
    entry.delete()
    audit.log(Area.EVENTS, action, text, actor=actor)
