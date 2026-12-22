"""Benachrichtigungen zur Abrechnung (Spec 5.6): Push-Benachrichtigung, sonst Mail.

Sofort (aus ``services`` nach dem Commit): eingereicht an alle, die freigeben dürfen; freigegeben oder zurückgegeben
an die Person bzw. ihre Vertreter. Über den Zeitplaner am Ersten eines Monats ab 9 Uhr (Ortszeit): Erinnerung an offene
Abrechnungen des Vormonats und, mit eingestellter Frist, an die Monate, deren Frist in diesem Monat endet.

Texte sind datensparsam: keine Beträge, keine Rückmeldung. Schlüssel je Anlass, damit nichts doppelt rausgeht.
"""

from __future__ import annotations

from datetime import date, datetime

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from portal.club import branding
from portal.club.models import Department
from portal.core import scheduler
from portal.events import organizers
from portal.notifications import services as notifications
from portal.notifications.models import SentNotification
from portal.people.models import Person
from portal.people.services import recipients

from . import rights, services
from .formats import month_text
from .models import Claim, ClaimStatus

KIND = "billing"
REMINDER_HOUR = 9


def _organizer(department: Department | None) -> str:
    return f"Abteilung {department.name}" if department else "Verein"


def _whose(person: Person) -> str:
    """„Deine Abrechnung“ an die Person selbst, an Vertreter mit Namen."""
    own = any(user.person_id == person.pk for user in recipients(person))
    return "Deine Abrechnung" if own else f"Die Abrechnung von {person}"


# Sofort: eingereicht und entschieden


def claim_submitted(claim: Claim) -> None:
    """Nach dem Commit an alle, die freigeben dürfen, außer der Person selbst und wer eingereicht hat."""
    # Texte und Schlüssel sofort festhalten: Die Abrechnung kann sich bis zum Versand noch ändern.
    key = f"billing-submitted-{claim.pk}-{claim.submitted_at.timestamp()}"
    subject = f"{claim.person}, {month_text(claim.month)}"
    late = " Sie ist verspätet." if claim.is_late else ""
    body = f"Abrechnung eingereicht: {subject}, {_organizer(claim.department)}.{late}"
    url = reverse("billing_claim", args=[claim.pk])
    department, submitter_id = claim.department, claim.submitted_by_id

    def send() -> None:
        prefix = branding.effective(department).name
        for user in rights.deciders(claim):
            if user.person_id == claim.person_id or user.pk == submitter_id:
                continue
            notifications.notify(
                user,
                key=f"{key}:{user.pk}",
                kind=KIND,
                title=f"Abrechnung eingereicht: {subject}",
                body=body,
                url=url,
                mail_prefix=prefix,
                department=department,
            )

    transaction.on_commit(send)


def claim_decided(claim: Claim) -> None:
    """Nach dem Commit an die Person bzw. ihre Vertreter: freigegeben oder zurückgegeben (ohne den Rückmeldetext)."""
    if claim.decided_at is None:
        return
    key = f"billing-decided-{claim.pk}-{claim.decided_at.timestamp()}"
    approved = claim.status == ClaimStatus.APPROVED
    month = month_text(claim.month)
    outcome = "wurde freigegeben" if approved else "wurde mit Rückmeldung zurückgegeben"
    title = f"Abrechnung {'freigegeben' if approved else 'zurückgegeben'}: {month}"
    person, department = claim.person, claim.department

    def send() -> None:
        notifications.notify_person(
            person,
            key,
            title,
            f"{_whose(person)} für {month} ({_organizer(department)}) {outcome}.",
            reverse("my_claims"),
            department=department,
            kind=KIND,
        )

    transaction.on_commit(send)


# Zeitplaner: Erinnerungen


def _reminder_day(now: datetime | None) -> date | None:
    """Heute, wenn jetzt erinnert wird: am Ersten eines Monats ab 9 Uhr (Ortszeit)."""
    local = timezone.localtime(now or timezone.now())
    return local.date() if local.day == 1 and local.hour >= REMINDER_HOUR else None


def _sent(prefix: str, month: date) -> list[list[str]]:
    """Schon verschickte Erinnerungen zum Monat, je Schlüssel in seine Teile zerlegt (eine Abfrage). Schlüssel:
    ``<prefix><person>[-<veranstalter>]-<JJJJ-MM>:<benutzer>``."""
    keys = SentNotification.objects.filter(key__startswith=prefix, key__contains=f"-{month:%Y-%m}:")
    return [key.removeprefix(prefix).split("-") for key in keys.values_list("key", flat=True)]


def notify_open_months(now: datetime | None = None) -> None:
    """Erinnerung an die offenen Abrechnungen des Vormonats: je Person eine Nachricht für alle Veranstalter."""
    today = _reminder_day(now)
    if today is None:
        return
    month = services.add_months(today.replace(day=1), -1)
    pending = services.open_organizers(month)
    done = {int(parts[0]) for parts in _sent("billing-reminder-", month)}
    for person, departments in pending:
        if person.pk in done:
            continue
        names = ", ".join(_organizer(department) for department in departments)
        notifications.notify_person(
            person,
            f"billing-reminder-{person.pk}-{month:%Y-%m}",
            f"Abrechnung für {month_text(month)} einreichen",
            f"{_whose(person)} für {month_text(month)} ist noch nicht eingereicht: {names}.",
            reverse("my_claims"),
            kind=KIND,
        )


def notify_deadlines(now: datetime | None = None) -> None:
    """Am Ersten des Monats, in dem eine Frist endet: je Person, Veranstalter und Monat eine Erinnerung."""
    today = _reminder_day(now)
    club = services.current_club()
    if today is None or club is None or not club.billing_deadline_months:
        return
    month = services.add_months(today.replace(day=1), -club.billing_deadline_months)
    due = services.deadline(month, club)
    if due is None:
        return
    pending = services.open_organizers(month)
    done = {(int(parts[0]), parts[1]) for parts in _sent("billing-deadline-", month)}
    for person, departments in pending:
        for department in departments:
            if (person.pk, organizers.scope_of(department)) in done:
                continue
            notifications.notify_person(
                person,
                f"billing-deadline-{person.pk}-{organizers.scope_of(department)}-{month:%Y-%m}",
                f"Frist für die Abrechnung {month_text(month)}",
                f"{_whose(person)} für {month_text(month)} ({_organizer(department)}) ist noch nicht eingereicht. "
                f"Die Frist endet am {due:%d.%m.%Y}.",
                reverse("my_claims"),
                department=department,
                kind=KIND,
            )


def register_jobs() -> None:
    for job in (notify_open_months, notify_deadlines):
        scheduler.register_periodic(job)
