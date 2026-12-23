"""Anzeige an Personenliste und Personenseite (Spec 5.2): Vormerkung mit Datum, Grund und Löschsperre, Filter
„Löschung vorgemerkt“ und die Menüeinträge „Auskunft“ und „Person löschen“. Angemeldet über die Registrierungen in
``people.services`` (``apps.PrivacyConfig.ready``); wer die Person sieht, sieht auch die Vormerkung."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone

from portal.people import rights as people_rights
from portal.people.models import Person
from portal.people.services import PersonAction

from . import holds, lifecycle, rights
from .models import DeletionSchedule

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from portal.accounts.models import User

    AnyUser = User | AnonymousUser

FILTER_KEY = "loeschung"
FILTER_LABEL = "Löschung vorgemerkt"


NOT_DELIVERED = "Löschung wartet auf Zustellung der Nachricht"
CHECK_MAIL = "Die Nachricht zur Löschung konnte noch nicht zugestellt werden; prüfe den E-Mail-Versand."


def notes(person_ids: list[int], detail: bool, user: AnyUser | None) -> dict[int, list[str]]:
    """Je vorgemerkter Person: in der Liste ein Text („Löschung am …“ bzw. „Löschung wartet …“), auf der
    Personenseite dazu der Grund. Was die Löschung aufhält, sehen nur Vereinsleiter und Vereinsadministratoren; andere
    sehen dann nur „Löschung vorgemerkt“ ohne (dann falsches) Datum:

    - eine Sperre, wenn sie über das Löschdatum hinaus reicht (sie verrät eine Abrechnung);
    - eine Nachricht, die noch nicht zugestellt ist, obwohl es einen Empfänger gibt
      (``lifecycle.awaiting_notice``). In der Liste hat sie Vorrang vor der Sperre, weil sie ein Eingreifen braucht.

    Feste Zahl Abfragen."""
    found = lifecycle.schedules(person_ids)
    if not found:
        return {}
    today = timezone.localdate()
    show_reasons = user is not None and people_rights.is_club_manager(user)
    held = holds.holds(list(found), today)
    undelivered = set(lifecycle.awaiting_notice().filter(person_id__in=list(found)).values_list("person_id", flat=True))
    result: dict[int, list[str]] = {}
    for person_id, schedule in found.items():
        hold = held.get(person_id)
        waiting = hold if hold is not None and (hold.until is None or hold.until >= schedule.due_on) else None
        pending = person_id in undelivered
        if pending and show_reasons:
            due = NOT_DELIVERED
        elif waiting or pending:
            # Ohne Recht auf den Grund: kein (dann falsches) Datum, nur „Löschung vorgemerkt“.
            due = f"Löschung {waiting.text}" if waiting and show_reasons else FILTER_LABEL
        else:
            due = f"Löschung am {schedule.due_on:%d.%m.%Y}"
        if not detail:
            result[person_id] = [due]
            continue
        if waiting and show_reasons and not pending:
            due = f"Löschung am {schedule.due_on:%d.%m.%Y}"
        lines = [f"{due}.", f"Kein Grund für die Speicherung mehr seit {schedule.unbound_since:%d.%m.%Y}."]
        if pending and show_reasons:
            lines.append(CHECK_MAIL)
        if waiting and show_reasons:
            lines.append(f"Löschung {waiting.text}.")
        result[person_id] = lines
    return result


def attention(today: date | None = None) -> tuple[int, int, int]:
    """Vorgemerkte Löschungen für „Zu tun“ und die Übersicht des Vereins: (alle, Nachricht nicht zugestellt, durch
    eine Sperre über das Löschdatum hinaus aufgehalten), nach denselben Regeln wie ``notes`` (eine nicht zugestellte
    Nachricht hat Vorrang vor der Sperre). Feste Zahl Abfragen."""
    found = dict(DeletionSchedule.objects.values_list("person_id", "due_on"))
    if not found:
        return 0, 0, 0
    held = holds.holds(list(found), today or timezone.localdate())
    undelivered = set(lifecycle.awaiting_notice().values_list("person_id", flat=True)) & set(found)
    waiting = {
        person_id
        for person_id, due_on in found.items()
        if (hold := held.get(person_id)) is not None and (hold.until is None or hold.until >= due_on)
    }
    return len(found), len(undelivered), len(waiting - undelivered)


def scheduled(persons: QuerySet[Person]) -> QuerySet[Person]:
    return persons.filter(deletion_schedule__isnull=False)


def actions(request: HttpRequest, person: Person) -> list[PersonAction]:
    """„Auskunft“ für die Vereinsleitung (Person und Vertreter finden sie unter „Meine Daten“), „Person löschen“."""
    result = []
    if people_rights.is_club_manager(request.user) and rights.can_export(request.user, person):
        url = reverse("privacy:export", args=[person.pk])
        result.append(PersonAction("Auskunft", url, icon="bi-file-earmark-text", club_only=True))
    if rights.can_delete(request.user, person):
        url = reverse("privacy:person_delete", args=[person.pk])
        result.append(PersonAction("Person löschen", url, icon="bi-trash", danger=True, club_only=True))
    return result
