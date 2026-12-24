"""Punkte „Termine“ und „Tagesplan“ (Ich) sowie „Veranstaltungen“ (Abteilung, Verein) für das Menü je Bereich
(``portal.core.areas``)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import time, timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from portal.core import overview
from portal.core.areas import Area, DepartmentFilter, Item, Slot, Viewer
from portal.core.overview import Figure
from portal.people import rights

from . import schedules, visibility
from .models import Occurrence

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
                args=(str(area.scope),),
            ),
        )


def figures(area: Area, viewer: Viewer, department_filter: DepartmentFilter | None = None) -> Iterator[Figure]:
    """„Termine diese Woche“ (Montag bis Sonntag, Ortszeit, ohne abgesagte) in der Übersicht, wo der Benutzer
    Veranstaltungen verwaltet: in der Abteilung ihre, im Verein die des Vereins und aller aktiven Abteilungen (wie
    die Liste dort), mit Filter „Abteilung“ nur die gezeigten."""
    if area.is_personal or not viewer.offices.manages(area.department):
        return
    today = timezone.localdate()
    monday = today - timedelta(days=today.weekday())
    week = Occurrence.objects.filter(
        starts_at__gte=schedules.local_datetime(monday, time.min),
        starts_at__lt=schedules.local_datetime(monday + timedelta(days=7), time.min),
        cancelled_at__isnull=True,
    )
    shown = overview.organizers_q("event__department", department_filter)
    if area.department is not None:
        week = week.filter(event__department=area.department)
    elif shown is not None:
        week = week.filter(shown)
    else:
        week = week.filter(Q(event__department__isnull=True) | Q(event__department__is_active=True))
    url = overview.filter_query(reverse("event_list", args=[str(area.scope)]), department_filter)
    yield Figure("Termine diese Woche", week.count(), url)
