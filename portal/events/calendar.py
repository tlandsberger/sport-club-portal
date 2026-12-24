"""Termine als iCalendar (RFC 5545): Kalenderdatei in den Mails an Gäste (Spec 6.11) und Kalender-Abo (Spec 6.12).

Jeder Termin ist ein ``VEVENT`` mit fester UID je Termin und Person (``termin-<Termin>-gast-<Person>``): Eine spätere
Mail mit derselben UID aktualisiert den Eintrag im Kalender, statt einen zweiten anzulegen. Zeiten stehen in UTC,
abgesagte Termine tragen ``STATUS:CANCELLED``. Der Link führt auf die Gast-Seite.

**Abo:** je Benutzer und eigener bzw. vertretener Person ein Feed mit eigenem Schlüssel, abrufbar ohne Anmeldung.
Deshalb wird bei jedem Abruf neu geprüft, ob der Benutzer aktiv ist und die Person noch zu ihm gehört
(``subscribable_persons``); der Feed enthält nur Daten dieser Person. UID je Termin und Person
(``termin-<Termin>-person-<Person>``).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import formats, timezone
from icalendar import Calendar
from icalendar import Event as CalendarEvent

from portal.core import audit
from portal.core.models import Area
from portal.people.models import Person
from portal.people.services import is_adult

from . import registration, visibility
from .models import (
    INACTIVE_STATUSES,
    CalendarFeed,
    CalendarHint,
    EventFavorite,
    GuestProfile,
    Occurrence,
    Participation,
    ParticipationStatus,
    new_feed_token,
)

PRODID = "-//Vereinsportal//Termine//DE"
PAST_DAYS = 180  # so weit zurück reichen die Teilnahmen im Abo
REFRESH = timedelta(hours=1)  # Abrufabstand für Kalender und für „zuletzt abgerufen“


def guest_uid(occurrence: Occurrence, person: Person) -> str:
    return f"termin-{occurrence.pk}-gast-{person.pk}"


def _calendar() -> Calendar:
    calendar = Calendar()
    calendar.add("prodid", PRODID)
    calendar.add("version", "2.0")
    calendar.add("method", "PUBLISH")
    return calendar


def _event(occurrence: Occurrence, uid: str, url: str, *, suffix: str = "", extra: Iterable[str] = ()) -> CalendarEvent:
    now = timezone.now()
    entry = CalendarEvent()
    entry.add("uid", uid)
    entry.add("dtstamp", now.astimezone(UTC))
    # Steigt mit jeder neuen Datei, damit Kalender die neuere Fassung übernehmen.
    entry.add("sequence", int(now.timestamp()) // 60)
    title = occurrence.event.title + suffix
    entry.add("summary", f"Abgesagt: {title}" if occurrence.is_cancelled else title)
    entry.add("dtstart", occurrence.starts_at.astimezone(UTC))
    entry.add("dtend", occurrence.ends_at.astimezone(UTC))
    if occurrence.place:
        entry.add("location", occurrence.place)
    event = occurrence.event
    host = f"Ausrichter: {event.host}" if event.is_external else ""
    texts = (host, event.host_url, occurrence.note, occurrence.cancel_reason, *extra)
    description = "\n\n".join(text for text in texts if text)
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


# Kalender-Abo


def subscribable_persons(user: Any) -> list[Person]:
    """Personen, deren Termine der Benutzer abonnieren darf: ``visibility.own_persons``, von den vertretenen nur die
    nicht Volljährigen (die Vertretung endet mit dem 18. Geburtstag, auch wenn die Verknüpfung noch besteht)."""
    persons = visibility.own_persons(user)
    return persons[:1] + [person for person in persons[1:] if not is_adult(person)]


def may_use(feed: CalendarFeed) -> bool:
    """Prüfung bei jedem Zugriff: Benutzer aktiv und die Person noch eigene oder vertretene."""
    return feed.person_id in {person.pk for person in subscribable_persons(feed.user)}


def use_or_drop(feed: CalendarFeed) -> bool:
    """Abruf über den Schlüssel: ``may_use``; ohne Berechtigung wird das Abo gelöscht (Ruling R19), damit der alte
    Link nicht wieder auflebt, wenn die Berechtigung zurückkommt (dann entsteht ein neues Abo mit neuem Schlüssel).
    Protokolliert ohne Schlüssel."""
    if may_use(feed):
        return True
    if CalendarFeed.objects.filter(pk=feed.pk).delete()[0]:
        audit.log(
            Area.EVENTS,
            "calendar_feed_delete",
            f"Kalender-Abo für {feed.person} gelöscht (keine Berechtigung mehr)",
            actor=None,
            person_id=feed.person_id,
            user_id=feed.user_id,
        )
    return False


def feeds_for(user: Any) -> list[CalendarFeed]:
    """Je eigener und vertretener Person ein Abo (fehlende werden angelegt), die eigene zuerst."""
    persons = subscribable_persons(user)
    existing = {feed.person_id: feed for feed in CalendarFeed.objects.filter(user=user, person__in=persons)}
    feeds = []
    for person in persons:
        feed = existing.get(person.pk)
        if feed is None:
            try:
                with transaction.atomic():
                    feed = CalendarFeed.objects.create(user=user, person=person)
                    audit.log(
                        Area.EVENTS,
                        "calendar_feed_create",
                        f"Kalender-Abo für {person} angelegt",
                        actor=user,
                        person_id=person.pk,
                        user_id=user.pk,
                    )
            except IntegrityError:  # gleichzeitig angelegt
                feed = CalendarFeed.objects.get(user=user, person=person)
        feed.person = person
        feeds.append(feed)
    return feeds


def renew(feed: CalendarFeed, by: Any) -> None:
    """Neuer Schlüssel für dieses Abo, der bisherige Link gilt sofort nicht mehr."""
    with transaction.atomic():
        feed.token = new_feed_token()
        feed.created_at = timezone.now()
        feed.last_fetched_at = None
        feed.save(update_fields=["token", "created_at", "last_fetched_at"])
        audit.log(
            Area.EVENTS,
            "calendar_feed_renew",
            f"Neuer Kalender-Link für {feed.person}",
            actor=by,
            person_id=feed.person_id,
            user_id=feed.user_id,
        )


def record_fetch(feed: CalendarFeed) -> None:
    """„Zuletzt abgerufen“ höchstens stündlich schreiben (ohne Protokoll); mit dem ersten Abruf ist der Hinweis
    erledigt."""
    now = timezone.now()
    if feed.last_fetched_at is not None and now - feed.last_fetched_at < REFRESH:
        return
    CalendarFeed.objects.filter(pk=feed.pk).update(last_fetched_at=now)
    dismiss_hint(feed.user)


def show_hint(user: Any) -> bool:
    return not CalendarHint.objects.filter(user=user).exists()


def dismiss_hint(user: Any) -> None:
    CalendarHint.objects.get_or_create(user=user)


def _participations(person: Person) -> dict[int, Participation]:
    """Teilnahmen (ohne abgemeldete und unbestätigte) der letzten 180 Tage und kommende, je Termin."""
    active_organizer = Q(occurrence__event__department__isnull=True) | Q(occurrence__event__department__is_active=True)
    rows = (
        Participation.objects.filter(
            active_organizer, person=person, occurrence__starts_at__gte=timezone.now() - timedelta(days=PAST_DAYS)
        )
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("occurrence__event", "function")
    )
    return {row.occurrence_id: row for row in rows}


def _favorite_occurrences(person: Person, taken: Iterable[int]) -> list[Occurrence]:
    """Kommende Termine der Favoriten ohne Teilnahme, die die Person selbst sieht."""
    events = EventFavorite.objects.filter(person=person).values("event_id")
    found = (
        visibility.person_occurrences(person)
        .filter(event_id__in=events, ends_at__gt=timezone.now())
        .exclude(pk__in=list(taken))
        .select_related("event")
    )
    return list(found)


def _subscribed(occurrence: Occurrence, person: Person, row: Participation | None) -> CalendarEvent:
    """Eintrag im Abo; ``row`` leer heißt Favorit ohne Teilnahme („unter Vorbehalt“)."""
    suffix = ""
    extra = []
    if row is None:
        suffix = " (unter Vorbehalt)"
    else:
        if row.function is not None:
            suffix += f" ({row.function.name})"
        if row.status == ParticipationStatus.WAITLIST:
            suffix += " (Warteliste)"
        # Übungsleiter melden sich nicht selbst ab.
        if row.function is None and not occurrence.is_cancelled and registration.can_self_unregister(occurrence):
            closes = timezone.localtime(occurrence.registration_closes_at or occurrence.starts_at)
            extra.append(f"Abmelden bis {formats.date_format(closes, 'd.m.Y H:i')}")
    url = settings.BASE_URL + reverse("occurrence_detail", args=[occurrence.pk])
    extra.append(f"Im Portal ansehen: {url}")
    uid = f"termin-{occurrence.pk}-person-{person.pk}"
    entry = _event(occurrence, uid, url, suffix=suffix, extra=extra)
    if row is None:
        if not occurrence.is_cancelled:
            entry["status"] = "TENTATIVE"
        entry.add("transp", "TRANSPARENT")
    return entry


def feed_ics(feed: CalendarFeed) -> bytes:
    """Der Feed einer Person; die Berechtigung prüft der Aufrufer (``may_use``)."""
    person = feed.person
    calendar = _calendar()
    calendar.add("x-wr-calname", f"Termine – {person.first_name}")
    calendar.add("refresh-interval", REFRESH, parameters={"VALUE": "DURATION"})
    calendar.add("x-published-ttl", "PT1H")
    participations = _participations(person)
    entries: list[tuple[Occurrence, Participation | None]] = [(row.occurrence, row) for row in participations.values()]
    entries += [(occurrence, None) for occurrence in _favorite_occurrences(person, participations)]
    for occurrence, row in sorted(entries, key=lambda item: (item[0].starts_at, item[0].pk)):
        calendar.add_component(_subscribed(occurrence, person, row))
    return calendar.to_ical()
