"""Hauptmenü an einer Stelle: Seitenleiste und Kacheln der Startseite zeigen dieselben Punkte, Gruppen und Icons.

Welche Punkte jemand sieht, steht in den Kontextvariablen der Apps (z. B. ``can_manage_people``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.urls import reverse


@dataclass(frozen=True)
class Item:
    label: str
    icon: str  # Bootstrap Icon, z. B. „bi-house“
    url_name: str
    description: str = ""
    active: tuple[str, ...] = ()  # weitere URL-Namen, bei denen der Punkt aktiv ist
    tile: bool = True  # auch als Kachel auf der Startseite
    sidebar: bool = True
    args: tuple[str | int, ...] = ()  # z. B. Veranstalter-Segment
    query: str = ""  # Filter ohne „?“, z. B. „abteilung=3“

    @property
    def url(self) -> str:
        url = reverse(self.url_name, args=self.args)
        return f"{url}?{self.query}" if self.query else url

    def is_active(self, url_name: str | None) -> bool:
        return url_name is not None and (url_name == self.url_name or url_name in self.active)


@dataclass
class Group:
    title: str  # leer: ohne Überschrift
    items: list[Item] = field(default_factory=list)


def groups(context: Any) -> list[Group]:
    """Gruppen mit den Punkten, die der angemeldete Benutzer sehen darf; leere Gruppen fallen weg.

    „Verein“ sehen Vereinsleiter und -administratoren, „Abteilungen“ die Abteilungsadministratoren ohne Vereinsrolle
    (nur ihre Abteilungen).
    """
    can = context.get
    own = Group("", [Item("Start", "bi-house", "home", tile=False)])
    if can("has_person"):
        own.items.append(
            Item("Meine Daten", "bi-person-vcard", "people:my_data", "Deine Daten und die deiner vertretenen Personen.")
        )
        own.items.append(
            Item(
                "Termine",
                "bi-calendar-week",
                "agenda",
                "Deine Termine und die deiner vertretenen Personen.",
                active=("occurrence_detail",),
            )
        )
    if can("is_trainer"):
        own.items.append(
            Item(
                "Tagesplan",
                "bi-calendar-day",
                "day_plan",
                "Termine des Tages, bei denen du Übungsleiter bist.",
            )
        )
    if can("has_trainer_persons"):
        own.items.append(
            Item(
                "Meine Abrechnung",
                "bi-receipt",
                "my_claims",
                "Stunden bestätigen und abrechnen, für dich und vertretene Personen.",
            )
        )
    if can("has_records"):
        own.items.append(
            Item(
                "Meine Nachweise",
                "bi-patch-check",
                "compliance_my_records",
                "Erklärungen abgeben und Nachweise einreichen, für dich und vertretene Personen.",
                active=("compliance_declaration",),
            )
        )
    manage = Group("Verwaltung")
    if can("can_see_people"):
        manage.items.append(
            Item(
                "Personen",
                "bi-people",
                "people:list",
                "Personen, Mitgliedschaften, Rollen und Einladungen.",
                active=("people:create", "people:detail", "people:edit", "people:department_fields"),
            )
        )
    if can("can_manage_club") or can("can_manage_any_events"):  # der Verein verwaltet immer
        manage.items.append(
            Item(
                "Veranstaltungen",
                "bi-calendar-event",
                "event_list",
                "Veranstaltungen und Termine, Arten und Funktionen.",
                active=(
                    *(f"event_{kind}{suffix}" for kind in ("type", "function") for suffix in ("s", "_create", "_edit")),
                    *("event_create", "event_detail", "event_edit", "event_cancel_range"),
                    *("schedule_create", "schedule_edit", "schedule_trainers"),
                    *("occurrence_create", "occurrence_edit", "occurrence_cancel"),
                ),
            )
        )
    if can("can_manage_rates"):
        manage.items.append(
            Item(
                "Stundensätze",
                "bi-cash-coin",
                "billing_rates_start",
                "Stundensätze der Übungsleiter je Funktion.",
                active=("billing_rates",),
            )
        )
    if can("can_review_claims"):
        manage.items.append(
            Item(
                "Abrechnungen",
                "bi-clipboard-check",
                "billing_claims_start",
                "Abrechnungen der Übungsleiter prüfen und freigeben.",
                active=("billing_claims", "billing_review", "billing_claim", "billing_claim_return"),
            )
        )
    if can("reviews_proofs"):
        manage.items.append(
            Item(
                "Nachweise prüfen",
                "bi-clipboard2-check",
                "compliance_review",
                "Eingereichte Nachweise der Übungsleiter annehmen oder ablehnen.",
                active=("compliance_proof_detail",),
            )
        )
    if can("can_manage_templates"):
        manage.items.append(
            Item(
                "Übersicht Nachweise",
                "bi-list-check",
                "compliance_overview_start",
                "Stand der Erklärungen, Nachweise und Einwilligungen.",
                active=("compliance_overview",),
            )
        )
        manage.items.append(
            Item(
                "Vorlagen",
                "bi-file-earmark-text",
                "compliance_start",
                "Vorlagen für Erklärungen, Nachweise und Einwilligungen.",
                active=(
                    "compliance_templates",
                    "compliance_template",
                    "compliance_template_new",
                    "compliance_version",
                    "compliance_version_new",
                ),
            )
        )
    club_pages = (
        "club_appearance",
        "club_departments",
        "club_department_create",
        "club_department_edit",
        "club_department_branding",
        "club_pictograms",
    )
    if can("can_manage_club"):
        manage.items.append(
            Item(
                "Verein",
                "bi-building",
                "club_settings",
                "Name, Texte, Erscheinungsbild und Abteilungen.",
                active=club_pages,
            )
        )
    elif can("can_configure_departments"):
        manage.items.append(
            Item(
                "Abteilungen",
                "bi-diagram-3",
                "club_departments",
                "Erscheinungsbild und eigene Felder deiner Abteilungen.",
                active=("club_department_branding",),
            )
        )
    tech = Group("Technik")
    # Vereinsadministratoren; ihr Zugang zum Django-Admin (``is_staff``) folgt der Rolle.
    if can("is_club_admin"):
        tech.items += [
            Item("Bausteine", "bi-grid-1x2", "components", tile=False),
            Item("Technische Verwaltung", "bi-wrench-adjustable", "admin:index", tile=False),
        ]
    return [group for group in (own, manage, tech) if group.items]
