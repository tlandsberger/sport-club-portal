"""Auskunft (Spec 5.6): alle Daten einer Person in festen Abschnitten, als Seite, PDF und JSON.

``collect`` liefert ein JSON-taugliches, geordnetes dict mit deutschen Abschnittsnamen (Datum ISO, Zeitpunkte in
Ortszeit). Die Teile aus ``events.services.export_person`` (Teilnahmen, Favoriten, Kalender-Abos, Gastdaten und die
dort angemeldeten Teile aus Abrechnung und Erklärungen) stehen unverändert je als eigener Abschnitt darin, danach die
Bestellungen im Shop (``shop.services.export_person``) und die Mitgliedschaft (``membership.services.export_person``:
Anträge, Austritte, Tarife, SEPA-Mandate; volle IBAN nur der eigenen Mandate und nur für die volljährige Person,
ihre Vertreter und Vereinsleiter, sonst maskiert). Nie
enthalten: Passwort-Hash, Passkey-Schlüssel, Tokens und Schlüssel (Einladung, E-Mail-Änderung, Gast-Seite,
Schnellzugang, Kalender-Abo, Sitzung), Endpoints und Schlüssel der Push-Benachrichtigungen, Fingerabdrücke von
Geräten, Dateiinhalte. Rechte prüft der Aufrufer (``rights.can_export``); feste Zahl Abfragen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from allauth.mfa.models import Authenticator
from allauth.usersessions.models import UserSession
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from portal.accounts.models import EmailChange, Invitation, KnownDevice
from portal.core import audit
from portal.core.models import Area, AuditEntry
from portal.events import services as event_services
from portal.events.models import ScheduleTrainer
from portal.membership import rights as membership_rights
from portal.membership import services as membership_services
from portal.notifications.models import PushNotificationSubscription, SentNotification
from portal.people import fields
from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    Person,
    Representation,
    RoleAssignment,
)
from portal.shop import services as shop_services

from . import lifecycle

if TYPE_CHECKING:
    from portal.accounts.models import User

FORMATS = {"page": "Seite", "pdf": "PDF", "json": "JSON"}
NONE_TEXT = "–"
EMPTY_TEXT = "Keine Einträge"
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def _moment(value: datetime | None) -> str | None:
    return timezone.localtime(value).isoformat() if value else None


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _organizer(department: Any) -> str:
    return f"Abteilung {department}" if department else "Verein"


# Abschnitte


def _person(person: Person) -> dict[str, Any]:
    names = (*Person.CORE_FIELDS, *Person.CONTACT_FIELDS)
    result: dict[str, Any] = {}
    for name in names:
        label = str(getattr(Person._meta.get_field(name), "verbose_name", name))
        value = getattr(person, name)
        if name == "gender":
            value = person.get_gender_display()
        result[label] = _day(value) if isinstance(value, date) else value
    result["Angelegt"] = _moment(person.created_at)
    result["Geändert"] = _moment(person.updated_at)
    return result


def _club(person: Person, today: date) -> dict[str, Any] | None:
    membership = ClubMembership.objects.filter(person=person).first()
    if membership is None:
        return None
    return {
        "Mitgliedsnummer": membership.member_number,
        "Eintritt": _day(membership.joined_on),
        "Austritt": _day(membership.left_on),
        "Aktiv": membership.is_active(today),
    }


def _departments(person: Person, today: date) -> list[dict[str, Any]]:
    rows = DepartmentMembership.objects.filter(person=person).select_related("department").order_by("joined_on", "pk")
    return [
        {
            "Abteilung": row.department.name,
            "Eintritt": _day(row.joined_on),
            "Austritt": _day(row.left_on),
            "Aktiv": row.is_active(today),
        }
        for row in rows
    ]


def _field_values(person: Person) -> list[dict[str, Any]]:
    """Alle gespeicherten Werte, auch von abgeschalteten Feldern; ohne Felddefinition der rohe Wert."""
    profiles = list(DepartmentProfile.objects.filter(person=person).select_related("department").order_by("pk"))
    definitions: dict[tuple[int, str], FieldDefinition] = {}
    if profiles:
        found = FieldDefinition.objects.filter(department__in=[p.department_id for p in profiles])
        definitions = {(item.department_id, item.key): item for item in found.prefetch_related("options")}
    result = []
    for profile in profiles:
        known = [(definitions.get((profile.department_id, key)), key, value) for key, value in profile.values.items()]
        known.sort(key=lambda item: (item[0] is None, item[0].position if item[0] else 0, item[1]))
        for definition, key, value in known:
            if value is None:
                continue
            label = definition.label if definition else key
            shown = fields.display_value(definition, value) if definition else str(value)
            result.append({"Abteilung": profile.department.name, "Feld": label, "Wert": shown})
    return result


def _roles(person: Person) -> list[dict[str, Any]]:
    rows = RoleAssignment.objects.filter(person=person).select_related("department").order_by("pk")
    return [
        {
            "Rolle": row.get_kind_display(),
            "Abteilung": row.department.name if row.department else None,
            "Darf eigene Abrechnungen freigeben": row.allows_self_approval,
            "Angelegt": _moment(row.created_at),
        }
        for row in rows
    ]


def _representations(person: Person) -> list[dict[str, Any]]:
    rows = (
        Representation.objects.filter(Q(representative=person) | Q(represented=person))
        .select_related("representative", "represented")
        .order_by("pk")
    )
    return [
        {
            "Vertreter": row.representative.display_name,
            "Vertretene Person": row.represented.display_name,
            "Seit": _moment(row.created_at),
        }
        for row in rows
    ]


def _schedules(person: Person) -> list[dict[str, Any]]:
    rows = (
        ScheduleTrainer.objects.filter(person=person)
        .select_related("schedule__event__department", "function")
        .order_by("schedule__event__title", "schedule__valid_from", "pk")
    )
    return [
        {
            "Veranstaltung": row.schedule.event.title,
            "Veranstalter": _organizer(row.schedule.event.department),
            "Zeitplan": str(row.schedule),
            "Funktion": row.function.name,
            "Gültig ab": _day(row.schedule.valid_from),
            "Gültig bis": _day(row.schedule.valid_until),
        }
        for row in rows
    ]


def _user(person: Person) -> tuple[dict[str, Any] | None, User | None]:
    """Benutzer ohne Passwort-Hash, Schlüssel und Tokens; Passkeys nur mit Namen, Geräte ohne Fingerabdruck,
    Push-Benachrichtigungen ohne Endpoint und Schlüssel, Sitzungen ohne Sitzungsschlüssel."""
    from portal.accounts.models import User

    user = User.objects.filter(person=person).first()
    if user is None:
        return None, None
    change = EmailChange.objects.filter(user=user).first()
    passkeys = Authenticator.objects.filter(user=user, type=Authenticator.Type.WEBAUTHN).order_by("created_at", "pk")
    devices = KnownDevice.objects.filter(user=user).order_by("first_seen", "pk")
    pushes = PushNotificationSubscription.objects.filter(user=user).order_by("created_at", "pk")
    sessions = UserSession.objects.filter(user=user).order_by("created_at", "pk")
    sent = SentNotification.objects.filter(user=user).order_by("created_at", "pk")
    data = {
        "E-Mail": user.email,
        "Angelegt": _moment(user.date_joined),
        "Zuletzt angemeldet": _moment(user.last_login),
        "Aktiv": user.is_active,
        "Deaktiviert am": _moment(user.deactivated_at),
        "Hinweis zur Löschung verschickt": _moment(user.deletion_notice_sent_at),
        "Passwort eingerichtet": user.has_usable_password(),
        "Zugang zur technischen Verwaltung": user.is_staff,
        "Offene E-Mail-Änderung": (
            {
                "Neue E-Mail": change.email,
                "Angefordert am": _moment(change.created_at),
                "Gültig bis": _moment(change.expires_at),
            }
            if change
            else None
        ),
        "Passkeys": [
            {
                "Name": str(row.data.get("name", "")),
                "Angelegt": _moment(row.created_at),
                "Zuletzt genutzt": _moment(row.last_used_at),
            }
            for row in passkeys
        ],
        "Bekannte Geräte": [
            {
                "Gerät": row.description,
                "Zuerst gesehen": _moment(row.first_seen),
                "Zuletzt gesehen": _moment(row.last_seen),
            }
            for row in devices
        ],
        "Geräte für Push-Benachrichtigungen": [
            {
                "Gerät": row.device,
                "Eingerichtet am": _moment(row.created_at),
                "Zuletzt genutzt": _moment(row.last_used_at),
            }
            for row in pushes
        ],
        "Sitzungen": [
            {
                "Browser": row.user_agent,
                "IP-Adresse": row.ip,
                "Angemeldet am": _moment(row.created_at),
                "Zuletzt aktiv": _moment(row.last_seen_at),
            }
            for row in sessions
        ],
        "Versandte Benachrichtigungen": [
            {"Titel": row.title, "Weg": row.get_channel_display(), "Am": _moment(row.created_at)} for row in sent
        ],
    }
    return data, user


def _invitations(person: Person) -> list[dict[str, Any]]:
    rows = Invitation.objects.filter(person=person).select_related("invited_by__person").order_by("created_at", "pk")
    return [
        {
            "E-Mail": row.email,
            "Eingeladen von": row.invited_by.display_name if row.invited_by else None,
            "Verschickt am": _moment(row.created_at),
            "Gültig bis": _moment(row.expires_at),
            "Angenommen am": _moment(row.accepted_at),
        }
        for row in rows
    ]


def _protocol(person: Person, user: User | None) -> list[dict[str, Any]]:
    """Einträge über die Person und über ihren Benutzer – nicht, was sie selbst bei anderen geändert hat."""
    about = Q(person_id=person.pk) | Q(user_id=user.pk) if user is not None else Q(person_id=person.pk)
    rows = AuditEntry.objects.filter(about).order_by("at", "pk")
    return [
        {"Zeitpunkt": _moment(row.at), "Bereich": row.get_area_display(), "Text": row.summary, "Von": row.who}
        for row in rows
    ]


def _schedule(person: Person) -> dict[str, Any] | None:
    found = lifecycle.schedule_of(person)
    if found is None:
        return None
    return {
        "Löschung am": _day(found.due_on),
        "Kein Grund für die Speicherung mehr seit": _day(found.unbound_since),
        "Vorgemerkt am": _moment(found.created_at),
        "Nachricht verschickt am": _moment(found.notice_sent_at),
    }


def collect(person: Person, today: date, *, viewer: Any = None) -> dict[str, Any]:
    """Alle Abschnitte der Auskunft in fester Reihenfolge; leere Listen bzw. ``None`` für Abschnitte ohne Daten.
    ``today`` entscheidet, ob Mitgliedschaften aktiv sind. ``viewer`` (wer die Auskunft abruft) entscheidet, ob die
    IBAN der SEPA-Mandate vollständig erscheint (``membership.rights.can_see_full_iban``); ohne ``viewer`` maskiert."""
    account, user = _user(person)
    full_iban = viewer is not None and membership_rights.can_see_full_iban(viewer, person)
    return {
        "Person": _person(person),
        "Vereinsmitgliedschaft": _club(person, today),
        "Abteilungen": _departments(person, today),
        "Abteilungsfelder": _field_values(person),
        "Rollen": _roles(person),
        "Vertretungen": _representations(person),
        "Fest eingeteilt": _schedules(person),
        "Benutzer": account,
        "Einladungen": _invitations(person),
        **event_services.export_person(person),
        "Bestellungen": shop_services.export_person(person),
        "Mitgliedschaft": membership_services.export_person(person, full_iban=full_iban),
        "Protokoll": _protocol(person, user),
        "Löschung vorgemerkt": _schedule(person),
    }


# Abruf


def filename(person: Person, today: date, extension: str) -> str:
    name = slugify(person.last_name.translate(_UMLAUTS)) or "person"
    return f"auskunft-{name}-{today:%Y-%m-%d}.{extension}"


def contains_full_iban(person: Person, viewer: Any) -> bool:
    """Enthält die Auskunft für ``viewer`` eine volle IBAN (Recht und Bankdaten vorhanden)?"""
    return membership_rights.can_see_full_iban(viewer, person) and membership_services.has_bank_data(person)


def log_access(person: Person, actor: Any, kind: str, *, full_iban: bool = False) -> None:
    """Jeder Abruf mit handelnder Person (``kind`` aus ``FORMATS``); mit Zusatz, wenn die volle IBAN enthalten war."""
    text = f"Auskunft abgerufen ({FORMATS[kind]})" + (" (mit voller IBAN)" if full_iban else "")
    audit.log(Area.PRIVACY, "export", text, actor=actor, person_id=person.pk)


# Anzeige (Seite und PDF)


@dataclass
class Table:
    columns: list[str]
    rows: list[list[str]]


@dataclass
class Block:
    """Ein Abschnitt zum Anzeigen: Angaben als Paare, Listen als Tabelle, verschachtelte Teile als Unterabschnitte.
    ``level`` ist die Überschriftenebene (2 = Abschnitt)."""

    title: str
    level: int = 2
    pairs: list[tuple[str, str]] = field(default_factory=list)
    table: Table | None = None
    children: list[Block] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.pairs or self.table or self.children)

    @property
    def heading_level(self) -> int:
        return min(self.level, 6)


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MOMENT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_MONTH = re.compile(r"^(\d{4})-(\d{2})$")


def text(value: Any) -> str:
    """Lesbarer Text für Seite und PDF: Datum TT.MM.JJJJ, Zeitpunkt mit Uhrzeit, Ja/Nein, leer als „–“."""
    if value is None or value == "" or value == [] or value == {}:
        return NONE_TEXT
    if isinstance(value, bool):
        return "Ja" if value else "Nein"
    if isinstance(value, dict):
        return "; ".join(f"{key}: {text(item)}" for key, item in value.items())
    if isinstance(value, list):
        return ", ".join(text(item) for item in value)
    if isinstance(value, str):
        if _DATE.match(value):
            try:
                return date.fromisoformat(value).strftime("%d.%m.%Y")
            except ValueError:
                return value
        if _MOMENT.match(value):
            try:
                return timezone.localtime(datetime.fromisoformat(value)).strftime("%d.%m.%Y %H:%M")
            except ValueError:
                return value
        if month := _MONTH.match(value):
            return f"{month[2]}/{month[1]}"
    return str(value)


def _entry_title(entry: dict[str, Any], number: int) -> str:
    scalars = [text(value) for value in entry.values() if not isinstance(value, list | dict)][:2]
    return " · ".join(item for item in scalars if item != NONE_TEXT) or f"Eintrag {number}"


def _block(title: str, value: Any, level: int) -> Block:
    block = Block(title, level)
    if value is None or value == [] or value == {}:
        return block
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, list) or (isinstance(item, dict) and item):
                block.children.append(_block(key, item, level + 1))
            else:
                block.pairs.append((key, text(item)))
        return block
    if isinstance(value, list):
        if not all(isinstance(item, dict) for item in value):
            block.table = Table(["Eintrag"], [[text(item)] for item in value])
        elif any(isinstance(item, list) for entry in value for item in entry.values()):
            # Einträge mit eigenen Listen (z. B. Zeilen einer Abrechnung) als eigene Unterabschnitte
            for number, entry in enumerate(value, start=1):
                block.children.append(_block(_entry_title(entry, number), entry, level + 1))
        else:
            columns: list[str] = []
            for entry in value:
                columns.extend(key for key in entry if key not in columns)
            block.table = Table(columns, [[text(entry.get(column)) for column in columns] for entry in value])
        return block
    block.pairs.append(("Wert", text(value)))
    return block


def blocks(data: dict[str, Any]) -> list[Block]:
    return [_block(title, value, 2) for title, value in data.items()]
