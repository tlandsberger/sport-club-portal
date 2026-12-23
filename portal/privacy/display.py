"""Anzeige an Personenliste und Personenseite (Spec 5.2): Vormerkung mit Datum, Grund und Löschsperre, Filter
„Löschung vorgemerkt“ und die Menüeinträge „Auskunft“ und „Person löschen“. Angemeldet über die Registrierungen in
``people.services`` (``apps.PrivacyConfig.ready``); wer die Person sieht, sieht auch die Vormerkung."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone

from portal.people import rights as people_rights
from portal.people.models import Person
from portal.people.services import PersonAction

from . import holds, lifecycle, rights

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from portal.accounts.models import User

    AnyUser = User | AnonymousUser

FILTER_KEY = "loeschung"
FILTER_LABEL = "Löschung vorgemerkt"


def notes(person_ids: list[int], detail: bool, user: AnyUser | None) -> dict[int, list[str]]:
    """Je vorgemerkter Person: in der Liste ein Text („Löschung am …“ bzw. „Löschung wartet …“), auf der
    Personenseite dazu der Grund. Eine Sperre erscheint nur, wenn sie über das Löschdatum hinaus reicht, und nur für
    Vereinsleiter und Vereinsadministratoren (sie verrät eine Abrechnung); andere sehen dann nur „Löschung
    vorgemerkt“ ohne Datum."""
    found = lifecycle.schedules(person_ids)
    if not found:
        return {}
    today = timezone.localdate()
    show_holds = user is not None and people_rights.is_club_manager(user)
    held = holds.holds(list(found), today)
    result: dict[int, list[str]] = {}
    for person_id, schedule in found.items():
        hold = held.get(person_id)
        waiting = hold if hold is not None and (hold.until is None or hold.until >= schedule.due_on) else None
        # Ohne Recht auf den Sperrtext: bei einer Sperre kein (dann falsches) Datum, nur „Löschung vorgemerkt“.
        due = FILTER_LABEL if waiting and not show_holds else f"Löschung am {schedule.due_on:%d.%m.%Y}"
        if not detail:
            result[person_id] = [f"Löschung {waiting.text}" if waiting and show_holds else due]
            continue
        lines = [f"{due}.", f"Kein Grund für die Speicherung mehr seit {schedule.unbound_since:%d.%m.%Y}."]
        if waiting and show_holds:
            lines.append(f"Löschung {waiting.text}.")
        result[person_id] = lines
    return result


def scheduled(persons: QuerySet[Person]) -> QuerySet[Person]:
    return persons.filter(deletion_schedule__isnull=False)


def actions(request: HttpRequest, person: Person) -> list[PersonAction]:
    """„Auskunft“ für die Vereinsleitung (Person und Vertreter finden sie unter „Meine Daten“), „Person löschen“."""
    result = []
    if people_rights.is_club_manager(request.user) and rights.can_export(request.user, person):
        url = reverse("privacy:export", args=[person.pk])
        result.append(PersonAction("Auskunft", url, icon="bi-file-earmark-text"))
    if rights.can_delete(request.user, person):
        url = reverse("privacy:person_delete", args=[person.pk])
        result.append(PersonAction("Person löschen", url, icon="bi-trash", danger=True))
    return result
