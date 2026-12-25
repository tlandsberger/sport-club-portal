"""Kapitel der Hilfe. Wer welches Kapitel sieht, folgt den Rechten aus ``portal/people/rights.py``."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from portal.events.visibility import trainer_person_ids
from portal.people import rights


def _public(user: Any) -> bool:
    return True


def _signed_in(user: Any) -> bool:
    return bool(getattr(user, "is_authenticated", False))


def _with_person(user: Any) -> bool:
    return rights.person_of(user) is not None


def _manages_people(user: Any) -> bool:
    return rights.is_club_manager(user) or rights.managed_departments(user).exists()


def _configures_departments(user: Any) -> bool:
    return rights.administered_departments(user).exists()


def _manages_club(user: Any) -> bool:
    return rights.is_club_manager(user)


def _manages_events(user: Any) -> bool:
    return bool(rights.event_organizers(user))


def _trainer_or_leader(user: Any) -> bool:
    return bool(trainer_person_ids(user)) or _manages_events(user)


@dataclass(frozen=True)
class Chapter:
    slug: str
    title: str
    icon: str
    group: str
    summary: str
    audience: str  # Für wen das Kapitel gilt (Rollen), steht oben im Kapitel
    visible: Callable[[Any], bool]

    @property
    def template(self) -> str:
        return f"help/chapters/{self.slug}.html"


GROUPS = (
    "Erste Schritte",
    "Ich und meine Familie",
    "Für Übungsleiter",
    "Für Abteilungen",
    "Für den Verein",
    "Datenschutz",
)

CHAPTERS = (
    Chapter(
        "erste-schritte",
        "Erste Schritte",
        "bi-rocket-takeoff",
        "Erste Schritte",
        "Einladung annehmen, anmelden mit Passkey, Passwort oder Code, das Portal als App.",
        "Alle, die eine Einladung bekommen haben",
        _public,
    ),
    Chapter(
        "zugang",
        "Mein Zugang",
        "bi-person-circle",
        "Erste Schritte",
        "Anmeldewege verwalten, E-Mail-Adresse ändern, Geräte, abmelden.",
        "Alle Benutzer",
        _signed_in,
    ),
    Chapter(
        "benachrichtigungen",
        "Benachrichtigungen",
        "bi-bell",
        "Erste Schritte",
        "Push-Benachrichtigungen einschalten, was per Mail kommt.",
        "Alle Benutzer",
        _signed_in,
    ),
    Chapter(
        "fragen",
        "Fragen und Kontakt",
        "bi-question-circle",
        "Erste Schritte",
        "Anmeldung klappt nicht, Mail kommt nicht an, Daten stimmen nicht.",
        "Alle",
        _public,
    ),
    Chapter(
        "ich-und-meine-familie",
        "Ich und meine Familie",
        "bi-house-heart",
        "Ich und meine Familie",
        "Die Startseite mit „Zu tun“, die Auswahl der Person und Namen in Knöpfen und Meldungen.",
        "Alle Benutzer; Vertreter auch für die Personen, die sie vertreten",
        _with_person,
    ),
    Chapter(
        "termine",
        "Termine",
        "bi-calendar-week",
        "Ich und meine Familie",
        "Termine sehen, an- und abmelden, Warteliste und Favoriten.",
        "Alle Benutzer; Vertreter auch für die Personen, die sie vertreten",
        _with_person,
    ),
    Chapter(
        "shop",
        "Shop",
        "bi-bag",
        "Ich und meine Familie",
        "Produkte bestellen und bezahlen; für die Leitung Bestellrunden, Beträge und Haken.",
        "Alle Benutzer; Vertreter auch für die Personen, die sie vertreten; Verwaltung für Leiter und Administratoren",
        _with_person,
    ),
    Chapter(
        "mitgliedschaft",
        "Mitgliedschaft",
        "bi-person-plus",
        "Ich und meine Familie",
        "Mitglied werden, Austritt und Bankverbindung; für die Vereinsleitung Anträge, Tarife und SEPA.",
        "Alle Benutzer; Vertreter auch für die Personen, die sie vertreten; Verwaltung für die Vereinsleitung",
        _with_person,
    ),
    Chapter(
        "meine-daten",
        "Meine Daten",
        "bi-person-vcard",
        "Ich und meine Familie",
        "Eigene Kontaktdaten und die der vertretenen Personen ansehen und ändern.",
        "Alle Benutzer; Vertreter auch für die Personen, die sie vertreten",
        _with_person,
    ),
    Chapter(
        "uebungsleiter",
        "Übungsleiter",
        "bi-person-badge",
        "Für Übungsleiter",
        "Funktionen übernehmen, vertreten, Teilnehmerliste und Stunden bestätigen.",
        "Übungsleiter, ihre Vertreter und die Leitung",
        _trainer_or_leader,
    ),
    Chapter(
        "abrechnung",
        "Abrechnung",
        "bi-receipt",
        "Für Übungsleiter",
        "Stunden einreichen, Stundensätze, Abrechnungen prüfen und freigeben.",
        "Übungsleiter, ihre Vertreter und die Leitung",
        _trainer_or_leader,
    ),
    Chapter(
        "nachweise",
        "Erklärungen, Nachweise und Einwilligungen",
        "bi-patch-check",
        "Für Übungsleiter",
        "Erklärungen abgeben, Nachweise einreichen und prüfen, Einwilligungen, Vorlagen, Erinnerungen.",
        "Übungsleiter, ihre Vertreter, Leiter und Administratoren",
        _trainer_or_leader,
    ),
    Chapter(
        "fuer-abteilungen",
        "Für Abteilungen",
        "bi-people",
        "Für Abteilungen",
        "Der Bereich deiner Abteilung: was wo im Menü steht.",
        "Abteilungsleiter, Abteilungsadministratoren, Vereinsleiter und Vereinsadministratoren",
        _manages_people,
    ),
    Chapter(
        "personen",
        "Personen verwalten",
        "bi-people",
        "Für Abteilungen",
        "Anlegen, CSV-Import, Mitgliedschaften, Rollen, Vertreter und Einladungen.",
        "Abteilungsleiter, Abteilungsadministratoren, Vereinsleiter und Vereinsadministratoren",
        _manages_people,
    ),
    Chapter(
        "veranstaltungen",
        "Veranstaltungen verwalten",
        "bi-calendar-event",
        "Für Abteilungen",
        "Veranstaltungen, Termine, Zielgruppen, Ferien und Feiertage.",
        "Abteilungsleiter, Abteilungsadministratoren, Vereinsleiter und Vereinsadministratoren",
        _manages_events,
    ),
    Chapter(
        "abteilungen",
        "Abteilungen einrichten",
        "bi-diagram-3",
        "Für Abteilungen",
        "Eigene Felder und Erscheinungsbild einer Abteilung.",
        "Abteilungsadministratoren und Vereinsadministratoren",
        _configures_departments,
    ),
    Chapter(
        "fuer-den-verein",
        "Für den Verein",
        "bi-building",
        "Für den Verein",
        "Der Bereich „Verein“: alle Abteilungen, Filter „Abteilung“, Vereinsaktionen.",
        "Vereinsleiter und Vereinsadministratoren",
        _manages_club,
    ),
    Chapter(
        "verein",
        "Verein einrichten",
        "bi-gear",
        "Für den Verein",
        "Name, Texte, Erscheinungsbild, Abteilungen und Piktogramme.",
        "Vereinsleiter und Vereinsadministratoren",
        _manages_club,
    ),
    Chapter(
        "datenschutz",
        "Datenschutz",
        "bi-shield-lock",
        "Datenschutz",
        "Auskunft über deine Daten, wann gelöscht wird, Volljährigkeit und Fristen.",
        "Alle Benutzer; Vertreter auch für die Personen, die sie vertreten",
        _signed_in,
    ),
)


def visible(user: Any) -> list[Chapter]:
    return [chapter for chapter in CHAPTERS if chapter.visible(user)]


def grouped(user: Any) -> list[tuple[str, list[Chapter]]]:
    chapters = visible(user)
    return [
        (group, [c for c in chapters if c.group == group])
        for group in GROUPS
        if any(c.group == group for c in chapters)
    ]


def get(slug: str, user: Any) -> Chapter | None:
    """Das Kapitel, wenn der Benutzer es sehen darf; prüft nur dieses eine Kapitel."""
    chapter = next((chapter for chapter in CHAPTERS if chapter.slug == slug), None)
    return chapter if chapter is not None and chapter.visible(user) else None
