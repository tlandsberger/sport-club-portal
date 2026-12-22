"""Mails an Gäste (Spec 6.11): Gäste haben keinen Benutzer, also keine Push-Benachrichtigung und kein
``notify_person``. Alles geht direkt per Mail an ``person.email``, im Branding des Veranstalters, mit dem Link auf die
Gast-Seite und – wo es um Termine geht – mit der aktuellen Kalenderdatei (``calendar.guest_ics``).

Ohne E-Mail-Adresse (Übungsleiter können Gäste ohne Adresse eintragen) geht nichts raus. Personen, die inzwischen
einen Benutzer haben oder vertreten werden, bekommen ihre Nachrichten über ``notices`` wie alle anderen.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import formats, timezone

from portal.accounts.services import greeting
from portal.club import branding
from portal.club.models import Club, Department
from portal.club.services import mail_sender
from portal.people.models import Person
from portal.people.services import recipients

from . import calendar
from .models import GuestProfile, Occurrence, Participation, ParticipationStatus

log = logging.getLogger(__name__)

PAGE_BUTTON = "Zur Gast-Seite"


def is_mail_guest(person: Person) -> bool:
    """Bekommt die Person Nachrichten als Gast per Mail? Gastdaten, eine Adresse und niemand, der sie im Portal
    erreicht (kein eigener Benutzer, keine Vertreter)."""
    if not person.email or not GuestProfile.objects.filter(person=person).exists():
        return False
    return not recipients(person)


def guest_ids(persons: Iterable[Person]) -> set[int]:
    """IDs der Personen mit Gastdaten, E-Mail-Adresse und ohne eigenen Benutzer – eine Abfrage; ``notice`` prüft für
    diese noch die Vertreter. Damit fragen Nachrichten an viele Mitglieder nicht je Person nach Gastdaten."""
    candidates = [person.pk for person in persons if person.email]
    if not candidates:
        return set()
    return set(
        GuestProfile.objects.filter(person_id__in=candidates, person__user__isnull=True).values_list(
            "person_id", flat=True
        )
    )


def send(
    person: Person,
    subject: str,
    body: str,
    *,
    department: Department | None,
    ics: bytes | None = None,
    button: str = PAGE_BUTTON,
) -> bool:
    """Mail an den Gast; Absätze in ``body`` durch Leerzeilen getrennt. Liefert, ob etwas verschickt wurde."""
    if not person.email:
        return False
    url = calendar.guest_page_url(person)
    context = {
        "club": Club.load(),
        "department": department,
        "greeting": greeting(person),
        "paragraphs": [part.strip() for part in body.split("\n\n") if part.strip()],
        "url": url,
        "button": button,
        "has_ics": ics is not None,
        "base_url": settings.BASE_URL,
    }
    prefix = branding.effective(department).name
    message = EmailMultiAlternatives(
        subject=f"{settings.EMAIL_SUBJECT_PREFIX}{prefix}: {subject}",
        body=render_to_string("events/email/guest.txt", context),
        from_email=mail_sender(),
        to=[person.email],
    )
    message.attach_alternative(render_to_string("events/email/guest.html", context), "text/html")
    if ics is not None:
        message.attach("termine.ics", ics, "text/calendar; charset=utf-8; method=PUBLISH")
    try:
        message.send()
    except Exception:
        # Versand läuft nach dem Commit; ein Fehler des Mail-Servers darf die Anfrage nicht scheitern lassen.
        log.exception("Mail an Gast %s fehlgeschlagen", person.pk)
        return False
    return True


def _when(occurrence: Occurrence) -> str:
    local = timezone.localtime(occurrence.starts_at)
    end = timezone.localtime(occurrence.ends_at)
    return f"{formats.date_format(local, 'D, d.m.Y')} von {local:%H:%M} bis {end:%H:%M} Uhr"


def line(occurrence: Occurrence, status: str = "") -> str:
    text = f"{occurrence.event.title}: {_when(occurrence)}"
    if occurrence.place:
        text += f", {occurrence.place}"
    return f"{text} ({status})" if status else text


def confirm_request(person: Person, occurrences: Iterable[Occurrence], department: Department | None) -> None:
    """„Bitte bestätigen“ nach der Anmeldung über den Anmeldelink, ohne Kalenderdatei."""
    listed = "\n".join(f"– {line(occurrence)}" for occurrence in occurrences)
    body = (
        f"du hast dich als Gast angemeldet:\n{listed}\n\n"
        "Bitte bestätige deine Anmeldung auf deiner Gast-Seite mit „Anmeldung bestätigen“. Ohne Bestätigung wird "
        "sie nach 24 Stunden gelöscht.\n\n"
        "Hast du dich nicht angemeldet, musst du nichts tun."
    )
    send(person, "Bitte bestätige deine Anmeldung", body, department=department, button="Anmeldung bestätigen")


def registered(person: Person, participations: list[Participation]) -> None:
    """„Angemeldet“ mit Kalenderdatei der Termine (nach dem Bestätigen, beim Eintragen, bei weiteren Terminen)."""
    if not participations or not is_mail_guest(person):
        return
    rows = [
        row for row in participations if row.status in (ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST)
    ]
    if not rows:
        return
    first = rows[0].occurrence
    listed = "\n".join(f"– {line(row.occurrence, row.get_status_display())}" for row in rows)
    body = f"du bist als Gast eingetragen:\n{listed}"
    if any(row.status == ParticipationStatus.WAITLIST for row in rows):
        body += "\n\nWird auf der Warteliste ein Platz frei, bekommst du eine Mail."
    subject = f"Angemeldet: {first.event.title}"
    ics = calendar.guest_ics(person, [row.occurrence for row in rows])
    send(person, subject, body, department=first.event.department, ics=ics)


def added(participation: Participation, by: Any = None) -> None:
    """Haken ``guest_added``: Übungsleiter oder Leitung haben den Gast eingetragen."""
    participation = Participation.objects.select_related("occurrence__event__department", "person").get(
        pk=participation.pk
    )
    registered(participation.person, [participation])


def notice(person: Person, occurrences: list[Occurrence], subject: str, body: str) -> None:
    """Nachricht zu Terminen (Absage, Änderung, Nachrücken, Ferien) mit der aktuellen Kalenderdatei."""
    if not occurrences or not is_mail_guest(person):
        return
    department = occurrences[0].event.department
    send(person, subject, body, department=department, ics=calendar.guest_ics(person, occurrences))
