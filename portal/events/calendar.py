"""Termine als iCalendar (RFC 5545): Kalenderdatei in den Mails an Gäste (Spec 6.11); das Kalender-Abo folgt.

Jeder Termin ist ein ``VEVENT`` mit fester UID je Termin und Person (``termin-<Termin>-gast-<Person>``): Eine spätere
Mail mit derselben UID aktualisiert den Eintrag im Kalender, statt einen zweiten anzulegen. Zeiten stehen in UTC,
abgesagte Termine tragen ``STATUS:CANCELLED``. Der Link führt auf die Gast-Seite.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC

from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from icalendar import Calendar
from icalendar import Event as CalendarEvent

from portal.people.models import Person

from .models import GuestProfile, Occurrence

PRODID = "-//Vereinsportal//Termine//DE"


def guest_uid(occurrence: Occurrence, person: Person) -> str:
    return f"termin-{occurrence.pk}-gast-{person.pk}"


def _calendar() -> Calendar:
    calendar = Calendar()
    calendar.add("prodid", PRODID)
    calendar.add("version", "2.0")
    calendar.add("method", "PUBLISH")
    return calendar


def _event(occurrence: Occurrence, uid: str, url: str) -> CalendarEvent:
    now = timezone.now()
    entry = CalendarEvent()
    entry.add("uid", uid)
    entry.add("dtstamp", now.astimezone(UTC))
    # Steigt mit jeder neuen Datei, damit Kalender die neuere Fassung übernehmen.
    entry.add("sequence", int(now.timestamp()) // 60)
    title = occurrence.event.title
    entry.add("summary", f"Abgesagt: {title}" if occurrence.is_cancelled else title)
    entry.add("dtstart", occurrence.starts_at.astimezone(UTC))
    entry.add("dtend", occurrence.ends_at.astimezone(UTC))
    if occurrence.place:
        entry.add("location", occurrence.place)
    description = "\n\n".join(text for text in (occurrence.note, occurrence.cancel_reason) if text)
    if description:
        entry.add("description", description)
    entry.add("status", "CANCELLED" if occurrence.is_cancelled else "CONFIRMED")
    if url:
        entry.add("url", url)
    return entry


def guest_page_url(person: Person) -> str:
    """Absoluter Link auf die Gast-Seite der Person (leer ohne Gastdaten)."""
    profile = GuestProfile.objects.filter(person=person).first()
    if profile is None:
        return ""
    return settings.BASE_URL + reverse("guest_page", args=[profile.token])


def guest_ics(person: Person, occurrences: Iterable[Occurrence]) -> bytes:
    """Kalenderdatei mit den Terminen für den Gast (``METHOD:PUBLISH``)."""
    calendar = _calendar()
    url = guest_page_url(person)
    for occurrence in occurrences:
        calendar.add_component(_event(occurrence, guest_uid(occurrence, person), url))
    return calendar.to_ical()
