"""Punkte „Termine“ und „Tagesplan“ (Ich) sowie „Veranstaltungen“ (Abteilung, Verein) für das Menü je Bereich
(``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator

from portal.core.areas import Area, Slot, Viewer
from portal.core.navigation import Item
from portal.people import rights

from . import visibility

EVENT_PAGES = (
    *(f"event_{kind}{suffix}" for kind in ("type", "function") for suffix in ("s", "_create", "_edit")),
    *("event_create", "event_detail", "event_edit", "event_cancel_range"),
    *("schedule_create", "schedule_edit", "schedule_trainers"),
    *("occurrence_create", "occurrence_edit", "occurrence_cancel"),
    *("closure_list", "closure_import", "target_group_templates"),
    *("target_group_template_create", "target_group_template_edit"),
)


def trainer_person_ids(viewer: Viewer) -> set[int]:
    """``visibility.trainer_person_ids`` einmal je Menü (auch für „Abrechnung“)."""
    ids: set[int] = viewer.memo("trainer_person_ids", lambda: visibility.trainer_person_ids(viewer.user))
    return ids


def area_items(area: Area, viewer: Viewer) -> Iterator[tuple[int, Item]]:
    if area.is_personal:
        own = rights.person_of(viewer.user)
        if own is None:
            return
        description = "Deine Termine und die deiner vertretenen Personen."
        yield Slot.AGENDA, Item("Termine", "bi-calendar-week", "agenda", description, active=("occurrence_detail",))
        if own.pk in trainer_person_ids(viewer):
            description = "Termine des Tages, bei denen du Übungsleiter bist."
            yield Slot.DAY_PLAN, Item("Tagesplan", "bi-calendar-day", "day_plan", description)
        return
    if viewer.offices.manages(area.department):  # ``people.rights.can_manage_events``
        yield (
            Slot.EVENTS,
            Item(
                "Veranstaltungen",
                "bi-calendar-event",
                "event_list",
                "Veranstaltungen und Termine, Ferien und Feiertage, Arten und Funktionen.",
                active=EVENT_PAGES,
                query=f"veranstalter={area.scope}",
            ),
        )
