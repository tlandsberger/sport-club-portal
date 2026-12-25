"""Mitgliedsanträge stellen: über das öffentliche Antragsformular „Mitglied werden“ (``submit_public``, gilt erst nach
der Bestätigung per Mail, ``confirm``) und unter „Ich“ (``submit_own``, für sich, vertretene Personen oder ein neues
Kind). Entscheiden nur Vereinsleiter (``duplicates``, ``compare``, ``decide``).

Regeln:

- Nur, solange „Mitgliedsanträge annehmen“ an ist und nichts fehlt (``accepting``; fehlende Voraussetzungen gelten wie
  „aus“).
- Eine Abteilungsmitgliedschaft setzt die Vereinsmitgliedschaft voraus, bestehend oder im selben Antrag. Wer schon
  Vereinsmitglied ist, beantragt nur Abteilungen. Je Mitgliedschaft ein Tarif, nur passende (``tariffs.fitting``).
- Bei Minderjährigen eine erziehungsberechtigte Person; deren E-Mail ist die Kontaktadresse.
- Einwilligungen: aktive Vorlagen des Vereins für „Vereinsmitglieder“ (wenn der Verein beantragt wird) und der
  gewählten Abteilungen für „Abteilungsmitglieder“, je mit der aktuellen Version. Einträge in ``compliance`` entstehen
  erst beim Annehmen.
- SEPA-Mandat: Kontoinhaber und IBAN verschlüsselt, Zustimmung zum angezeigten Mandatstext (Schnappschuss).
- Öffentlich: Honeypot, höchstens ``REQUEST_LIMIT`` Anträge je IP-Hash und Stunde, keine Auskunft darüber, ob es
  die Person schon gibt (immer neue Daten, gleiche Antwort, gleiche Mail).
"""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
import string
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import F, Prefetch, Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from portal.accounts import services as accounts_services
from portal.club.models import Club, Department
from portal.compliance import catalog, consents
from portal.compliance.models import Audience, Kind, Template, TemplateVersion
from portal.core import audit, crypto
from portal.core.models import Area
from portal.events import guests
from portal.notifications.services import notify
from portal.people import rights as people_rights
from portal.people import services as people_services
from portal.people.models import ClubMembership, DepartmentMembership, Gender, Person, Representation, RoleKind

from . import config, mandates, rights, tariffs
from .changes import own_changes
from .mandates_validation import BANK_UNREADABLE, mask_iban, normalize_bic, normalize_iban
from .models import Decision, MembershipRequest, MembershipSettings, RequestItem, RequestStatus, Tariff

REQUEST_LIMIT = 5
REQUEST_WINDOW = timedelta(hours=1)
ADDRESS_LIMIT = 3  # unbestätigte Anträge an dieselbe Kontaktadresse ...
ADDRESS_WINDOW = timedelta(hours=24)  # ... innerhalb dieser Zeit
CONFIRM_DAYS = 7
REFERENCE_LATER = "wird mit der Annahme vergeben"

CLOSED = "Zurzeit nehmen wir keine Anträge über das Portal an."
TOO_MANY = "Von deinem Anschluss kamen zu viele Mitgliedsanträge. Bitte versuche es in einer Stunde noch einmal."
NAME_MISSING = "Gib bitte Vor- und Nachnamen an."
BIRTH_DATE_MISSING = "Gib bitte das Geburtsdatum an."
BIRTH_DATE_FUTURE = "Das Geburtsdatum liegt in der Zukunft."
ADDRESS_MISSING = "Gib bitte die Adresse an (Straße und Hausnummer, Postleitzahl, Ort)."
EMAIL_MISSING = "Gib bitte eine E-Mail-Adresse an."
EMAIL_INVALID = "Die E-Mail-Adresse ist ungültig."
GUARDIAN_MISSING = "Bei Minderjährigen gib bitte Vorname, Nachname und E-Mail einer erziehungsberechtigten Person an."
DEPARTMENT_NEEDS_CLUB = "Eine Abteilungsmitgliedschaft setzt die Mitgliedschaft im Verein voraus."
NOTHING_CHOSEN = "Wähl bitte mindestens eine Mitgliedschaft."
NO_DEPARTMENT_CHOSEN = "Wähl bitte mindestens eine Abteilung."
TARIFF_UNFIT = "Dieser Tarif passt nicht (mehr). Bitte wähl einen anderen."
DEPARTMENT_UNAVAILABLE = "Diese Abteilung lässt sich nicht (mehr) beantragen."
ALREADY_MEMBER = "In dieser Abteilung ist die Person schon Mitglied."
CONSENT_MISSING = "Beantworte bitte jede Einwilligung."
HOLDER_MISSING = "Gib bitte den Kontoinhaber an."
MANDATE_NOT_AGREED = "Ohne SEPA-Mandat lässt sich der Antrag nicht stellen."
TERMS_NOT_ACCEPTED = "Bitte bestätige, dass du die Kündigungsregeln und die Datenschutzerklärung gelesen hast."
NEW_PERSON_ADULT = (
    "Für eine weitere Person beantragst du hier nur, wenn sie minderjährig ist. Volljährige stellen den Antrag selbst "
    "über „Mitglied werden“."
)
CONSENTS_CHANGED = "Die Einwilligungen haben sich inzwischen geändert. Bitte lies sie noch einmal und antworte neu."
MANDATE_TEXT_CHANGED = (
    "Der Text des SEPA-Mandats hat sich inzwischen geändert. Bitte lies ihn noch einmal und erteile das Mandat neu."
)
FORM_STATE_MAX_AGE = 2 * 60 * 60  # Sekunden: so lange bleibt der Zwischenstand des Formulars in der Sitzung
# Sitzungsschlüssel des Zwischenstands: öffentliches Formular und Antrag unter „Ich“
FORM_STATE_KEY = "membership_apply"
OWN_FORM_STATE_KEY = "membership_apply_own"

APPLICANT_FIELDS = (*Person.CORE_FIELDS, *Person.CONTACT_FIELDS)
GUARDIAN_FIELDS = ("first_name", "last_name", "email", "phone")


class RequestLimitError(ValidationError):
    """Zu viele Anträge von derselben IP-Adresse."""


class StaleError(ValidationError):
    """Einwilligungen oder Mandatstext haben sich geändert, seit sie angezeigt wurden; ``step`` ist der Schritt des
    Formulars, der noch einmal gezeigt werden muss."""

    def __init__(self, message: str, *, step: str) -> None:
        super().__init__(message)
        self.step = step


def expire_form_states(now: float | None = None) -> int:
    """Veraltete Zwischenstände des Antragsformulars (älter als ``FORM_STATE_MAX_AGE``) aus den Datenbank-Sitzungen
    entfernen, sonst bleibt die Sitzung unverändert (auch ihr Ablauf). Abgelaufene Sitzungen bleiben liegen, die
    löscht der tägliche Job. Liefert die Zahl der geänderten Sitzungen."""
    moment = time.time() if now is None else now
    store = SessionStore()
    count = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        data = session.get_decoded()
        stale = [
            key
            for key in (FORM_STATE_KEY, OWN_FORM_STATE_KEY)
            if key in data and moment - float(data[key].get("at") or 0) > FORM_STATE_MAX_AGE
        ]
        if not stale:
            continue
        for key in stale:
            del data[key]
        # Nur, wenn die Sitzung seit dem Lesen nicht neu gespeichert wurde; sonst beim nächsten Lauf.
        count += Session.objects.filter(pk=session.pk, session_data=session.session_data).update(
            session_data=store.encode(data)
        )
    return count


def expire_form_states_job() -> None:
    expire_form_states()


def accepting() -> bool:
    """Nimmt das Portal Mitgliedsanträge an? Siehe ``config.accepting``."""
    return config.accepting()


def _counted_address(ip: str | None) -> str:
    """Gezählte Adresse: IPv4 einzeln, IPv6 je /64-Netz (ein Anschluss hat meist ein ganzes /64)."""
    try:
        address = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ip or ""
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False).network_address) + "/64"
    return str(address)


def ip_hash(ip: str | None) -> str:
    """SHA-256 der IP-Adresse (IPv6: des /64-Netzes) mit dem geheimen Schlüssel: zählbar, nicht zurückzurechnen."""
    return hashlib.sha256(f"{settings.SECRET_KEY}:membership-request:{_counted_address(ip)}".encode()).hexdigest()


def is_address_limited(email: str, now: Any = None) -> bool:
    """Gingen an diese Kontaktadresse in den letzten 24 Stunden schon ``ADDRESS_LIMIT`` unbestätigte Anträge?"""
    now = now or timezone.now()
    recent = MembershipRequest.objects.filter(
        status=RequestStatus.DRAFT,
        confirmed_at__isnull=True,
        email__iexact=email.strip(),
        created_at__gte=now - ADDRESS_WINDOW,
    )
    return recent.count() >= ADDRESS_LIMIT


def is_rate_limited(ip: str | None, now: Any = None) -> bool:
    now = now or timezone.now()
    recent = MembershipRequest.objects.filter(ip_hash=ip_hash(ip), created_at__gte=now - REQUEST_WINDOW)
    return recent.count() >= REQUEST_LIMIT


# Was sich beantragen lässt


def is_club_member(person: Person | None, on: date | None = None) -> bool:
    """Laufende (oder schon vereinbarte) Vereinsmitgliedschaft: Dann wird nur noch eine Abteilung beantragt."""
    if person is None:
        return False
    day = on or timezone.localdate()
    return ClubMembership.objects.filter(person=person).filter(Q(left_on__isnull=True) | Q(left_on__gte=day)).exists()


def member_department_ids(person: Person | None, on: date | None = None) -> set[int]:
    if person is None:
        return set()
    day = on or timezone.localdate()
    rows = DepartmentMembership.objects.filter(person=person).filter(Q(left_on__isnull=True) | Q(left_on__gte=day))
    return set(rows.values_list("department_id", flat=True))


def offered_departments(person: Person | None = None) -> list[Department]:
    """Aktive Abteilungen mit mindestens einem aktiven Tarif, ohne die, in denen die Person schon Mitglied ist."""
    taken = member_department_ids(person)
    rows = (
        Department.objects.filter(is_active=True, tariffs__is_active=True).distinct().order_by("position", "name", "pk")
    )
    return [department for department in rows if department.pk not in taken]


def _age_person(person: Person | None, birth_date: date | None) -> Person:
    return person if person is not None else Person(birth_date=birth_date)


def tariff_choices(department: Department | None, *, person: Person | None, birth_date: date | None) -> list[Tariff]:
    """Passende aktive Tarife des Vereins (``None``) bzw. einer Abteilung."""
    return tariffs.fitting(department, _age_person(person, birth_date), timezone.localdate())


def consent_templates(*, club: bool, departments: Iterable[Department]) -> list[tuple[Template, TemplateVersion]]:
    """Einwilligungen im Antrag: aktive Vorlagen des Vereins mit Zielgruppe „Vereinsmitglieder“ (nur, wenn der Verein
    beantragt wird) und der gewählten Abteilungen mit Zielgruppe „Abteilungsmitglieder“, je mit der aktuellen
    Version; Vorlagen ohne Version entfallen. Erst der Verein, dann die Abteilungen in ihrer Reihenfolge."""
    chosen = list(departments)
    ids = [department.pk for department in chosen]
    rows = Template.objects.filter(kind=Kind.CONSENT, is_active=True).filter(
        Q(department__isnull=True) | Q(department_id__in=ids)
    )
    found = [
        template
        for template in rows
        if (template.department_id is None and club and Audience.CLUB_MEMBERS in template.audience)
        or (template.department_id is not None and Audience.DEPARTMENT_MEMBERS in template.audience)
    ]
    order = {pk: index for index, pk in enumerate(ids)}
    found.sort(key=lambda item: (-1 if item.department_id is None else order[item.department_id], item.name, item.pk))
    versions = catalog.current_versions(found)
    return [(template, versions[template.pk]) for template in found if template.pk in versions]


def mandate_text(*, reference: str = "{Mandatsreferenz}") -> str:
    """Mandatstext mit Verein und Gläubiger-ID; die Mandatsreferenz bleibt Platzhalter (vergeben beim Annehmen)."""
    stored = MembershipSettings.load()
    return config.render_mandate_text(
        stored.mandate_text, creditor_id=stored.creditor_id, club_name=Club.load().name, reference=reference
    )


def mandate_text_hash(text: str | None = None) -> str:
    """Prüfsumme des Mandatstexts (wie angezeigt): erkennt, ob er sich seit der Anzeige geändert hat."""
    return hashlib.sha256((mandate_text() if text is None else text).encode()).hexdigest()


def masked_iban(found: MembershipRequest) -> str:
    """IBAN als „•••• 1234“; lässt sie sich nicht entschlüsseln, ein Hinweis statt eines Fehlers."""
    if not found.iban_encrypted:
        return ""
    try:
        return mask_iban(crypto.decrypt(found.iban_encrypted))
    except crypto.DecryptError:
        return BANK_UNREADABLE


# Prüfen


def _date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _text(values: dict[str, Any] | None, name: str) -> str:
    return str((values or {}).get(name) or "").strip()


def _check_email(value: str, errors: list[str]) -> None:
    try:
        validate_email(value)
    except ValidationError:
        errors.append(EMAIL_INVALID)


def clean_applicant(values: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    """Angaben zur Person aus dem Formular: Pflicht sind Name, Geburtsdatum und Adresse; E-Mail prüft der Aufrufer
    (bei Minderjährigen optional)."""
    cleaned: dict[str, Any] = {name: _text(values, name) for name in APPLICANT_FIELDS if name != "birth_date"}
    born = _date(values.get("birth_date"))
    if not cleaned["first_name"] or not cleaned["last_name"]:
        errors.append(NAME_MISSING)
    if born is None:
        errors.append(BIRTH_DATE_MISSING)
    elif born > timezone.localdate():
        errors.append(BIRTH_DATE_FUTURE)
    if not (cleaned["street"] and cleaned["postal_code"] and cleaned["city"]):
        errors.append(ADDRESS_MISSING)
    if cleaned["gender"] not in Gender.values:
        cleaned["gender"] = ""
    if cleaned["email"]:
        _check_email(cleaned["email"], errors)
    cleaned["birth_date"] = born
    return cleaned


def clean_guardian(values: dict[str, Any] | None, errors: list[str]) -> dict[str, str]:
    cleaned = {name: _text(values, name) for name in GUARDIAN_FIELDS}
    if not (cleaned["first_name"] and cleaned["last_name"] and cleaned["email"]):
        errors.append(GUARDIAN_MISSING)
    elif cleaned["email"]:
        _check_email(cleaned["email"], errors)
    return cleaned


def is_minor_born(birth_date: date | None) -> bool:
    """Minderjährig nach dem Geburtsdatum (wie ``rights.is_minor``; ohne Geburtsdatum volljährig)."""
    return birth_date is not None and not people_services.is_adult(Person(birth_date=birth_date))


@dataclass
class _Prepared:
    person: Person | None
    applicant: dict[str, Any]
    guardian: dict[str, str] | None
    email: str
    items: list[tuple[Department | None, Tariff]]
    consents: list[dict[str, Any]]
    holder: str
    iban: str
    bic: str


def _pick_tariff(tariff_id: Any, choices: Sequence[Tariff]) -> Tariff | None:
    try:
        wanted = int(tariff_id)
    except TypeError, ValueError:
        return None
    return next((item for item in choices if item.pk == wanted), None)


def _item_order(item: tuple[Department | None, Tariff]) -> tuple[int, int, str]:
    department = item[0]
    return (0, 0, "") if department is None else (1, department.position, department.name)


def _items(data: dict[str, Any], person: Person | None, birth_date: date | None, errors: list[str]) -> list[Any]:
    """Beantragte Mitgliedschaften: Verein (nur ohne laufende Vereinsmitgliedschaft) und Abteilungen."""
    member = is_club_member(person)
    items: list[tuple[Department | None, Tariff]] = []
    if not member and data.get("club_tariff") not in (None, ""):
        tariff = _pick_tariff(data["club_tariff"], tariff_choices(None, person=person, birth_date=birth_date))
        if tariff is None:
            errors.append(TARIFF_UNFIT)
        else:
            items.append((None, tariff))
    wanted = {int(key): value for key, value in (data.get("departments") or {}).items() if value not in (None, "")}
    if wanted:
        departments = {item.pk: item for item in Department.objects.filter(pk__in=wanted)}
        offered = {item.pk for item in offered_departments()}
        taken = member_department_ids(person)
        for department_id, tariff_id in wanted.items():
            department = departments.get(department_id)
            if department is None or department_id not in offered:
                errors.append(DEPARTMENT_UNAVAILABLE)
                continue
            if department_id in taken:
                errors.append(ALREADY_MEMBER)
                continue
            tariff = _pick_tariff(tariff_id, tariff_choices(department, person=person, birth_date=birth_date))
            if tariff is None:
                errors.append(TARIFF_UNFIT)
                continue
            items.append((department, tariff))
        items.sort(key=_item_order)
        has_club = member or any(department is None for department, _ in items)
        if any(department is not None for department, _ in items) and not has_club:
            errors.append(DEPARTMENT_NEEDS_CLUB)
    if not items and not errors:
        errors.append(NO_DEPARTMENT_CHOSEN if member else NOTHING_CHOSEN)
    return items


def _consents(data: dict[str, Any], items: list[Any], errors: list[str]) -> list[dict[str, Any]]:
    answers = {int(key): value for key, value in (data.get("consents") or {}).items()}
    club = any(department is None for department, _ in items)
    departments = [department for department, _ in items if department is not None]
    templates = consent_templates(club=club, departments=departments)
    shown = data.get("consent_versions")
    if shown is not None:
        current = {template.pk: version.pk for template, version in templates}
        if current != {int(key): int(value) for key, value in shown.items()}:
            raise StaleError(CONSENTS_CHANGED, step="consents")
    rows = []
    for template, version in templates:
        if not isinstance(answers.get(template.pk), bool):
            errors.append(CONSENT_MISSING)
            break
        rows.append(
            {"template": template.pk, "version": version.pk, "number": version.number, "granted": answers[template.pk]}
        )
    return rows


def _mandate(data: dict[str, Any], errors: list[str]) -> tuple[str, str, str]:
    values = data.get("mandate") or {}
    shown = values.get("text_hash")
    if shown is not None and shown != mandate_text_hash():
        raise StaleError(MANDATE_TEXT_CHANGED, step="mandate")
    holder = _text(values, "holder")
    if not holder:
        errors.append(HOLDER_MISSING)
    iban = bic = ""
    try:
        iban = normalize_iban(_text(values, "iban"))
    except ValidationError as problem:
        errors.extend(problem.messages)
    try:
        bic = normalize_bic(_text(values, "bic"))
    except ValidationError as problem:
        errors.extend(problem.messages)
    if not values.get("agreed"):
        errors.append(MANDATE_NOT_AGREED)
    return holder, iban, bic


def _person_values(person: Person) -> dict[str, Any]:
    values: dict[str, Any] = {name: getattr(person, name) for name in APPLICANT_FIELDS}
    return values


def _guardian_values(own: Person, user: Any) -> dict[str, str]:
    return {
        "first_name": own.first_name,
        "last_name": own.last_name,
        "email": getattr(user, "email", "") or own.email,
        "phone": own.phone,
    }


def keeps_mandate(person: Person | None, *, by: Any = None) -> bool:
    """Antrag unter „Ich“ (``by``) für eine vorhandene Person mit laufendem SEPA-Mandat: Das Mandat gilt weiter, der
    Antrag fragt keins ab. Über das öffentliche Formular immer mit Mandat (keine Auskunft, ob jemand existiert)."""
    return by is not None and person is not None and mandates.active_of(person) is not None


def prepare(data: dict[str, Any], *, person: Person | None = None, by: Any = None) -> _Prepared:
    """Antrag prüfen, ohne zu speichern. ``by`` gesetzt: Antrag unter „Ich“ (Kontaktadresse und erziehungsberechtigte
    Person ist der Benutzer); ``person``: vorhandene Person. Fehler gesammelt als ``ValidationError``."""
    errors: list[str] = []
    own = people_rights.person_of(by) if by is not None else None
    if person is not None:
        applicant = _person_values(person)
        minor = rights.is_minor(person)
    else:
        applicant = clean_applicant(data.get("applicant") or {}, errors)
        minor = is_minor_born(applicant["birth_date"])
    birth_date = applicant["birth_date"]
    guardian: dict[str, str] | None = None
    if own is not None:
        if person is None and not minor and birth_date is not None:
            errors.append(NEW_PERSON_ADULT)
        email = getattr(by, "email", "") or own.email
        if minor:
            guardian = _guardian_values(own, by)
    elif minor:
        guardian = clean_guardian(data.get("guardian"), errors)
        email = guardian["email"]
    else:
        email = applicant["email"]
        if not email:
            errors.append(EMAIL_MISSING)
    items = _items(data, person, birth_date, errors)
    consents = _consents(data, items, errors)
    if keeps_mandate(person, by=by):
        # Ruling T3-4: unter „Ich“ gilt ein laufendes Mandat der Person weiter, kein neues.
        holder = iban = bic = ""
    else:
        holder, iban, bic = _mandate(data, errors)
    if not data.get("terms_accepted"):
        errors.append(TERMS_NOT_ACCEPTED)
    if errors:
        raise ValidationError(list(dict.fromkeys(errors)))
    applicant["birth_date"] = birth_date.isoformat() if birth_date else None
    return _Prepared(person, applicant, guardian, email, items, consents, holder, iban, bic)


def _items_text(items: Iterable[tuple[Department | None, Tariff]]) -> str:
    return ", ".join("Verein" if department is None else department.name for department, _ in items)


def _used(form_key: str) -> MembershipRequest | None:
    """Antrag, der aus diesem Zwischenstand schon entstanden ist."""
    return MembershipRequest.objects.filter(form_key=form_key).first() if form_key else None


def _create_once(prepared: _Prepared, *, form_key: str, **kwargs: Any) -> tuple[MembershipRequest, bool]:
    """Antrag anlegen; ein Zwischenstand (``form_key``) ergibt höchstens einen Antrag – auch bei zwei gleichzeitigen
    Absendungen (eindeutige Kennung in der Datenbank). Liefert den Antrag und ob er neu ist."""
    try:
        with transaction.atomic():
            return _create(prepared, form_key=form_key, **kwargs), True
    except IntegrityError:
        found = _used(form_key)
        if found is None:
            raise
        return found, False


def _create(
    prepared: _Prepared, *, status: str, by: Any, ip: str | None = None, form_key: str = ""
) -> MembershipRequest:
    now = timezone.now()
    found = MembershipRequest(
        status=status,
        person=prepared.person,
        applicant=prepared.applicant,
        guardian=prepared.guardian,
        email=prepared.email,
        submitted_by=by,
        consents=prepared.consents,
        bic=prepared.bic,
        mandate_text=mandate_text() if prepared.iban else "",
        mandate_agreed_at=now if prepared.iban else None,
        form_key=form_key,
    )
    if status == RequestStatus.DRAFT:
        found.confirm_token = secrets.token_urlsafe(32)
        found.ip_hash = ip_hash(ip)
    else:
        found.confirmed_at = now
    if prepared.iban:
        found.set_bank(prepared.holder, prepared.iban)
    found.save()
    RequestItem.objects.bulk_create(
        [RequestItem(request=found, department=department, tariff=tariff) for department, tariff in prepared.items]
    )
    return found


# Öffentliches Antragsformular


def confirm_url(found: MembershipRequest) -> str:
    return settings.BASE_URL + reverse("membership_apply_confirm", args=[found.confirm_token])


def _send_confirm_request(found: MembershipRequest) -> None:
    """„Bitte bestätige deinen Mitgliedsantrag“ mit Link – ohne Bankdaten, für bekannte und unbekannte Adressen
    gleich."""
    addressee = found.guardian or found.applicant
    context = {
        "greeting": accounts_services.greeting(Person(first_name=addressee.get("first_name", ""))),
        "name": found.display_name,
        "url": confirm_url(found),
        "days": CONFIRM_DAYS,
    }
    accounts_services.send_template_mail(
        "Bitte bestätige deinen Mitgliedsantrag", "membership/email/request_confirm", context, found.email
    )


def submit_public(data: dict[str, Any], *, ip: str | None) -> MembershipRequest:
    """Antrag über das öffentliche Antragsformular: unbestätigt speichern und den Link zum Bestätigen schicken.
    Ausgefüllter Honeypot (``data["website"]``): nichts speichern, ein ungespeicherter Antrag zurück (die Seite tut,
    als hätte es geklappt). Zu viele Anträge von der IP-Adresse: ``RequestLimitError``; geschlossen oder fehlerhaft:
    ``ValidationError`` (Einwilligungen oder Mandatstext seit der Anzeige geändert: ``StaleError``). Gingen an die
    Kontaktadresse in 24 Stunden schon ``ADDRESS_LIMIT`` unbestätigte Anträge, entsteht nichts (ungespeicherter
    Antrag, keine Mail). Mit ``data["form_key"]`` (Kennung des Zwischenstands) entsteht daraus höchstens ein
    Antrag; ein zweites Absenden
    liefert den ersten, ohne zweite Mail."""
    if _text(data, "website"):
        return MembershipRequest()
    form_key = _text(data, "form_key")
    if (used := _used(form_key)) is not None:
        return used
    if not accepting():
        raise ValidationError(CLOSED)
    prepared = prepare(data)
    # Begrenzung und Anlegen in einer Transaktion (SQLite ``IMMEDIATE``: gleichzeitige Absendungen warten
    # aufeinander und zählen den jeweils anderen Antrag mit).
    with transaction.atomic():
        if is_rate_limited(ip):
            raise RequestLimitError(TOO_MANY)
        if is_address_limited(prepared.email):
            # Höchstens ``ADDRESS_LIMIT`` unbestätigte Anträge je Zieladresse in 24 Stunden: kein weiterer Antrag,
            # keine weitere Mail; nach außen dieselbe Antwort (keine Auskunft über die Adresse).
            return MembershipRequest()
        found, new = _create_once(prepared, form_key=form_key, status=RequestStatus.DRAFT, by=None, ip=ip)
        if not new:
            return found
        audit.log(
            Area.MEMBERSHIP,
            "request_create",
            f"{request_label(found)} über das Antragsformular eingegangen (unbestätigt): {_items_text(prepared.items)}",
            actor=None,
        )
        transaction.on_commit(lambda: _send_confirm_request(found))
    return found


def request_label(found: MembershipRequest) -> str:
    """Bezeichnung im Änderungsprotokoll (Ruling T6-6): mit Person deren Name (der Eintrag hängt an ihr und geht mit
    ihr), ohne Person nur die Nummer – keine Namen oder Adressen, die beim Löschen des Antrags stehen blieben."""
    if found.person_id is not None:
        return f"Mitgliedsantrag für „{found.display_name}“"
    return f"Mitgliedsantrag Nr. {found.pk}"


def _confirmable(found: MembershipRequest | None) -> bool:
    return found is not None and found.created_at >= timezone.now() - timedelta(days=CONFIRM_DAYS)


def token_state(token: str) -> tuple[MembershipRequest | None, str]:
    """Stand eines Bestätigungslinks: ``"open"`` (noch zu bestätigen), ``"confirmed"`` (schon bestätigt) oder
    ``"invalid"`` (unbekannt oder abgelaufen; dann ohne Antrag)."""
    found = MembershipRequest.objects.filter(confirm_token=token).first() if token else None
    if found is not None and found.confirmed_at is not None:
        return found, "confirmed"
    if found is not None and found.status == RequestStatus.DRAFT and _confirmable(found):
        return found, "open"
    return None, "invalid"


def confirm(token: str) -> MembershipRequest | None:
    """Bestätigungslink: Der Antrag gilt als gestellt. Schon bestätigt: derselbe Antrag, unverändert (kein zweiter
    Antrag). Unbekannt oder älter als ``CONFIRM_DAYS`` Tage: ``None``."""
    found, state = token_state(token)
    if found is None or state == "confirmed":
        return found
    now = timezone.now()
    with transaction.atomic():
        updated = MembershipRequest.objects.filter(
            pk=found.pk,
            status=RequestStatus.DRAFT,
            confirmed_at__isnull=True,
            created_at__gte=now - timedelta(days=CONFIRM_DAYS),
        ).update(status=RequestStatus.SUBMITTED, confirmed_at=now)
        if updated:
            audit.log(
                Area.MEMBERSHIP,
                "request_confirm",
                f"{request_label(found)} per Mail bestätigt",
                actor=None,
            )
    # Inzwischen gelöscht (Aufräumjob) oder von anderer Seite bestätigt: neu laden statt eines Fehlers.
    current = MembershipRequest.objects.filter(pk=found.pk).first()
    if current is None or current.confirmed_at is None:
        return None
    return current


# Unter „Ich“


def can_apply_for_new(user: Any) -> bool:
    """Ein neues (minderjähriges) Kind anmelden: volljährige Benutzer (bzw. ohne Geburtsdatum)."""
    own = people_rights.person_of(user)
    return own is not None and not rights.is_minor(own)


def applicable_persons(user: Any) -> list[Person]:
    """Personen, für die der Benutzer unter „Ich“ einen Antrag stellt: die eigene (nicht minderjährig) und die
    vertretenen (``rights.acts_for``)."""
    own = people_rights.person_of(user)
    if own is None:
        return []
    return [person for person in people_services.family_of(own) if rights.acts_for(user, person)]


def open_request_for(person: Person) -> MembershipRequest | None:
    return (
        MembershipRequest.objects.filter(person=person, status=RequestStatus.SUBMITTED, decided_at__isnull=True)
        .order_by("-pk")
        .first()
    )


def submit_own(person: Person | None, data: dict[str, Any], *, by: Any) -> MembershipRequest:
    """Antrag unter „Ich“, ohne Bestätigung per Mail: für die eigene Person (nicht minderjährig), eine vertretene
    (``rights.acts_for``, sonst ``PermissionDenied``) oder ``None`` für ein neues minderjähriges Kind, das der
    Benutzer vertritt. Kontaktadresse ist der Benutzer. Je Person höchstens ein offener Antrag; ``data["form_key"]``
    wie bei ``submit_public``."""
    if people_rights.person_of(by) is None:
        raise PermissionDenied
    if person is not None and not rights.acts_for(by, person):
        raise PermissionDenied
    if person is None and not can_apply_for_new(by):
        raise PermissionDenied
    form_key = _text(data, "form_key")
    if (used := _used(form_key)) is not None and used.submitted_by_id == by.pk:
        return used
    if not accepting():
        raise ValidationError(CLOSED)
    prepared = prepare(data, person=person, by=by)
    with transaction.atomic():
        if (used := _used(form_key)) is not None and used.submitted_by_id == by.pk:
            return used
        if person is not None and open_request_for(person) is not None:
            raise ValidationError(f"Für {person.display_name} gibt es schon einen offenen Mitgliedsantrag.")
        found, new = _create_once(prepared, form_key=form_key, status=RequestStatus.SUBMITTED, by=by)
        if not new:
            return found
        audit.log(
            Area.MEMBERSHIP,
            "request_submit",
            f"{request_label(found)} gestellt: {_items_text(prepared.items)}",
            actor=by,
            person_id=person.pk if person is not None else None,
        )
    return found


def requests_of(user: Any) -> QuerySet[MembershipRequest]:
    """Anträge, die der Benutzer unter „Ich“ sieht: selbst gestellte und die der eigenen und vertretenen Personen
    (ohne unbestätigte)."""
    own = people_rights.person_of(user)
    if own is None:
        return MembershipRequest.objects.none()
    family = [person.pk for person in people_services.family_of(own)]
    return (
        MembershipRequest.objects.filter(Q(submitted_by=user) | Q(person_id__in=family))
        .exclude(status=RequestStatus.DRAFT)
        .select_related("person")
        .prefetch_related("items__department", "items__tariff")
        .distinct()
    )


def submitted_requests() -> QuerySet[MembershipRequest]:
    """Eingegangene Anträge für den Reiter „Anträge“ (ohne unbestätigte), feste Zahl Abfragen."""
    return (
        MembershipRequest.objects.exclude(status=RequestStatus.DRAFT)
        .select_related("person")
        .prefetch_related("items__department", "items__tariff")
    )


def open_requests() -> QuerySet[MembershipRequest]:
    """Eingegangene, noch nicht entschiedene Anträge (älteste zuerst)."""
    return submitted_requests().filter(status=RequestStatus.SUBMITTED, decided_at__isnull=True).order_by("created_at")


def decided_requests() -> QuerySet[MembershipRequest]:
    return submitted_requests().filter(decided_at__isnull=False).order_by("-decided_at", "-pk")


def open_request_count(user: Any) -> int:
    """Zahl der Anträge, über die der Vereinsleiter entscheiden kann (für „Zu tun“): offen und keine eigene Sache
    nach ``is_own_matter``. Feste Zahl Abfragen (ohne offene Anträge nur eine)."""
    rows = list(MembershipRequest.objects.filter(status=RequestStatus.SUBMITTED, decided_at__isnull=True))
    if not rows:
        return 0
    mine = _own_persons(user)
    return sum(not is_own_matter(user, found, mine=mine) for found in rows)


def _own_persons(user: Any) -> list[Person]:
    """Die eigene und die vertretenen Personen samt Benutzer (für ``is_own_matter``), eine Abfrage."""
    own = people_rights.person_of(user)
    if own is None:
        return []
    return list(
        Person.objects.filter(Q(pk=own.pk) | Q(representatives__representative=own)).select_related("user").distinct()
    )


def is_own_matter(
    user: Any,
    found: MembershipRequest,
    target: Person | None = None,
    guardian_target: Person | None = None,
    *,
    mine: list[Person] | None = None,
) -> bool:
    """Niemand entscheidet über die eigene Sache (ADR 0006): Antrag vom Benutzer selbst gestellt, für die eigene oder
    eine vertretene Person (im Verein gibt es keine erlaubte eigene Freigabe), Zusammenführen mit einer solchen
    Person bzw. die eigene Person als Vertretung. Öffentliches Formular auch ohne gewähltes Ziel: eine E-Mail-Adresse
    des Antrags (Kontaktadresse, Person, erziehungsberechtigte Person) ist die des Benutzers oder seiner Person, oder
    die eigene bzw. eine vertretene Person wäre eine mögliche Doppelung (``duplicates``, ``guardian_duplicates``).

    ``mine``: ``_own_persons(user)``, wenn schon geladen; dann ohne weitere Abfragen."""
    if found.submitted_by_id is not None and found.submitted_by_id == getattr(user, "pk", None):
        return True
    own = people_rights.person_of(user)
    if own is None:
        return False
    mine = _own_persons(user) if mine is None else mine
    ids = {person.pk for person in mine}
    if found.person_id in ids or (target is not None and target.pk in ids):
        return True
    if guardian_target is not None and own.pk == guardian_target.pk:
        return True
    addresses = {address.strip().lower() for address in (getattr(user, "email", ""), own.email) if address}
    if addresses & _request_emails(found):
        return True
    return any(_would_duplicate(found, person) for person in mine)


_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _iequal(stored: str, value: str) -> bool:
    """Wie ``__iexact`` unter SQLite: Groß- und Kleinschreibung zählt nur bei ASCII-Buchstaben nicht."""
    return stored.translate(_ASCII_LOWER) == value.translate(_ASCII_LOWER)


def _would_duplicate(found: MembershipRequest, person: Person) -> bool:
    """Stünde ``person`` unter ``duplicates`` oder ``guardian_duplicates`` des Antrags? Ohne Abfragen (``person`` mit
    geladenem Benutzer)."""
    user = getattr(person, "user", None)
    addresses = [value for value in (person.email, user.email if user is not None else "") if value]

    def same_name(values: dict[str, Any]) -> bool:
        first, last = _text(values, "first_name"), _text(values, "last_name")
        return bool(first and last) and _iequal(person.first_name, first) and _iequal(person.last_name, last)

    def same_address(values: dict[str, Any]) -> bool:
        email = _text(values, "email")
        return bool(email) and any(_iequal(address, email) for address in addresses)

    if found.person_id is None:
        born = applicant_value(found, "birth_date")
        if same_address(found.applicant):
            return True
        if born is not None and person.birth_date == born and same_name(found.applicant):
            return True
    if not found.guardian or found.submitted_by_id is not None:
        return False
    return same_address(found.guardian) or same_name(found.guardian)


def _request_emails(found: MembershipRequest) -> set[str]:
    values = (found.email, _text(found.applicant, "email"), _text(found.guardian, "email"))
    return {value.strip().lower() for value in values if value}


def club_membership_of(person: Person | None) -> ClubMembership | None:
    """Laufende (oder schon vereinbarte) Vereinsmitgliedschaft, auch mit künftigem Austritt."""
    if person is None:
        return None
    day = timezone.localdate()
    return ClubMembership.objects.filter(person=person).filter(Q(left_on__isnull=True) | Q(left_on__gte=day)).first()


# Entscheiden (nur Vereinsleiter)

ALREADY_DECIDED = "Über diesen Mitgliedsantrag ist schon entschieden."
NOT_ALL_DECIDED = "Entscheide bitte über jede beantragte Mitgliedschaft."
JOINED_ON_MISSING = "Gib bitte für jede angenommene Mitgliedschaft das Eintrittsdatum an."
REASON_MISSING = "Gib bitte für jede abgelehnte Mitgliedschaft eine Begründung an."
TARGET_UNKNOWN = "Zusammenführen geht nur mit einer der angezeigten möglichen Doppelungen."
TARIFF_FOREIGN = "Der Tarif passt nicht zur Mitgliedschaft."
ALREADY_MEMBER_NOTE = "schon Mitglied"
OWN_MATTER = (
    "Das ist eine eigene Sache (du selbst oder eine Person, die du vertrittst). Darüber entscheidet ein anderer "
    "Vereinsleiter."
)
NO_OTHER_HEAD = (
    "Zurzeit gibt es keinen anderen Vereinsleiter. Der Antrag bleibt liegen, bis es einen weiteren gibt. Ernenne "
    "einen weiteren Vereinsleiter oder bitte einen Vereinsadministrator darum."
)
HOW = "Mitgliedsantrag"
NOTIFICATION_KIND = "membership"


def applicant_value(found: MembershipRequest, name: str) -> Any:
    value = found.applicant.get(name)
    if name == "birth_date":
        return _date(value)
    return value or ""


def _ordered(rows: QuerySet[Person]) -> list[Person]:
    return list(rows.distinct().order_by("last_name", "first_name", "pk"))


def duplicates(found: MembershipRequest) -> list[Person]:
    """Mögliche Doppelungen der beantragten Person: gleicher Vor- und Nachname mit gleichem Geburtsdatum oder gleiche
    E-Mail-Adresse (an der Person oder ihrem Benutzer), auch Gäste. Für Anträge zu einer bekannten Person (unter
    „Ich“) keine."""
    if found.person_id is not None:
        return []
    first, last = _text(found.applicant, "first_name"), _text(found.applicant, "last_name")
    born = applicant_value(found, "birth_date")
    email = _text(found.applicant, "email")
    condition = Q(pk__in=[])
    if first and last and born is not None:
        condition |= Q(first_name__iexact=first, last_name__iexact=last, birth_date=born)
    if email:
        condition |= Q(email__iexact=email) | Q(user__email__iexact=email)
    return _ordered(Person.objects.filter(condition))


def guardian_duplicates(found: MembershipRequest) -> list[Person]:
    """Mögliche Doppelungen der erziehungsberechtigten Person (öffentliches Formular): gleiche E-Mail-Adresse (an der
    Person oder ihrem Benutzer) oder gleicher Vor- und Nachname. Unter „Ich“ ist sie bekannt (der Benutzer)."""
    if not found.guardian or found.submitted_by_id is not None:
        return []
    first, last = _text(found.guardian, "first_name"), _text(found.guardian, "last_name")
    email = _text(found.guardian, "email")
    condition = Q(pk__in=[])
    if first and last:
        condition |= Q(first_name__iexact=first, last_name__iexact=last)
    if email:
        condition |= Q(email__iexact=email) | Q(user__email__iexact=email)
    return _ordered(Person.objects.filter(condition))


@dataclass(frozen=True)
class FieldRow:
    """Feld im Vergleich „gespeichert“ – „aus dem Antrag“. ``choice``: beides gefüllt und verschieden, die
    Vereinsleitung wählt (Vorgabe: gespeicherter Wert bleibt); sonst wird ein leeres Feld gefüllt."""

    name: str
    label: str
    stored: Any
    applied: Any
    choice: bool


def compare(found: MembershipRequest, person: Person) -> list[FieldRow]:
    """Felder, in denen sich Antrag und gespeicherte Person unterscheiden (leere Werte im Antrag zählen nicht)."""
    rows = []
    labels = audit.labels_for(Person, APPLICANT_FIELDS)
    for name in APPLICANT_FIELDS:
        applied = applicant_value(found, name)
        stored = getattr(person, name)
        if applied in ("", None) or applied == stored:
            continue
        # Die E-Mail-Adresse einer vorhandenen Person wird nie ohne ausdrückliche Wahl übernommen (Einladung).
        choice = stored not in ("", None) or name == "email"
        rows.append(FieldRow(name, labels[name], stored, applied, choice))
    return rows


def _merged_values(found: MembershipRequest, person: Person, choices: dict[str, str]) -> dict[str, Any]:
    return {
        row.name: row.applied for row in compare(found, person) if not row.choice or choices.get(row.name) == "take"
    }


@dataclass
class _Choice:
    item: RequestItem
    accept: bool
    joined_on: date | None
    tariff: Tariff
    reason: str
    # Verein angenommen, die Person ist aber schon Vereinsmitglied: kein neuer Eintritt.
    already: bool = False
    # Bei ``already``: erklärter Austritt der bestehenden Mitgliedschaft (bleibt bestehen).
    left_on: date | None = None


def _choices(
    found: MembershipRequest, items: dict[int, tuple[Any, ...]], club: ClubMembership | None = None
) -> list[_Choice]:
    """Entscheidung je beantragter Mitgliedschaft prüfen; Fehler gesammelt als ``ValidationError``. ``club``: die
    laufende Vereinsmitgliedschaft der Person (auch mit erklärtem, noch nicht wirksamem Austritt) – dann ist der
    Posten „Verein“ beim Annehmen schon erledigt, das eingegebene Eintrittsdatum wird nicht verwendet, und Abteilungen
    brauchen keinen angenommenen Verein. Eine schon beendete Mitgliedschaft zählt nicht: Dann ist es ein
    Wiedereintritt über ``join_club``."""
    errors: list[str] = []
    rows = list(found.items.select_related("department", "tariff"))
    if {item.pk for item in rows} != {int(key) for key in items}:
        raise ValidationError(NOT_ALL_DECIDED)
    chosen = []
    for item in rows:
        accept, joined_on, tariff, reason = items[item.pk]
        tariff = (tariff or item.tariff) if accept else item.tariff
        reason = (reason or "").strip()
        already = False
        left_on = None
        if accept and club is not None and item.department_id is None:
            already, joined_on, reason, left_on = True, club.joined_on, ALREADY_MEMBER_NOTE, club.left_on
        if accept and joined_on is None:
            errors.append(JOINED_ON_MISSING)
        if accept and tariff.department_id != item.department_id:
            errors.append(TARIFF_FOREIGN)
        if not accept and not reason:
            errors.append(REASON_MISSING)
        chosen.append(_Choice(item, bool(accept), joined_on if accept else None, tariff, reason, already, left_on))
    wanted = next((choice for choice in chosen if choice.item.department_id is None), None)
    member = club is not None or (wanted is not None and wanted.accept)
    if not member and any(c.accept for c in chosen if c.item.department_id):
        errors.append(DEPARTMENT_NEEDS_CLUB)
    if errors:
        raise ValidationError(list(dict.fromkeys(errors)))
    return chosen


def _guardian_name(found: MembershipRequest) -> str:
    guardian = found.guardian or {}
    return f"{guardian.get('first_name', '')} {guardian.get('last_name', '')}".strip()


def _person_for(
    found: MembershipRequest, target: Person | None, field_choices: dict[str, str], by: Any, *, member_now: bool
) -> Person:
    """Beantragte Person: die bekannte (unter „Ich“), die gewählte Doppelung (Felder nach Wahl ergänzt) oder neu. Eine
    Rolle Gast endet vorher (``events.guests.end_guest``), damit Gastdaten nur über ``guests`` geändert werden – aber
    nur, wenn die Vereinsmitgliedschaft schon begonnen hat (``member_now``); sonst beendet sie der tägliche Job
    (``end_guests_of_new_members``)."""
    if found.person is not None:
        if member_now:
            guests.end_guest(found.person, by)
        return found.person
    if target is not None:
        if member_now:
            guests.end_guest(target, by)
        values = _merged_values(found, target, field_choices)
        if values:
            people_services.update_person(target, values, by, fields=tuple(values), how=HOW)
        return target
    data = {name: applicant_value(found, name) for name in APPLICANT_FIELDS}
    return people_services.create_person(data, by, how=HOW)


def _representative_for(found: MembershipRequest, guardian_target: Person | None, by: Any) -> Person | None:
    """Wer die minderjährige Person vertritt: unter „Ich“ der Benutzer, sonst die gewählte Doppelung der
    erziehungsberechtigten Person oder eine neue Person (ohne Mitgliedschaft)."""
    if not found.guardian:
        return None
    if found.submitted_by is not None:
        return people_rights.person_of(found.submitted_by)
    if guardian_target is not None:
        return guardian_target
    data = {name: _text(found.guardian, name) for name in GUARDIAN_FIELDS}
    return people_services.create_person(data, by, how=f"{HOW}, erziehungsberechtigt")


NO_STORED_EMAIL = "An der Person ist keine E-Mail-Adresse gespeichert."
EMAIL_NOT_CONFIRMED = (
    "Die gespeicherte E-Mail-Adresse fehlt oder weicht vom Antrag ab. Lade bei Bedarf über die Personenseite ein."
)
NO_REPRESENTATIVE = "Für die minderjährige Person gibt es keine Vertretung aus dem Antrag."
SUBMITTER_GONE = (
    "Den Benutzer, der den Antrag gestellt hat, gibt es nicht mehr: Vertretung und Einladung aus dem Antrag entfallen."
)


def _confirmed_address(stored: str, found: MembershipRequest) -> str:
    """Einladungsadresse einer schon vorhandenen Person: nur ihre gespeicherte Adresse und nur, wenn der Antrag sie
    ebenfalls nennt (öffentlich per Link bestätigt). Eine Adresse allein aus dem Antrag lädt nie eine vorhandene
    Person ein."""
    return stored if stored and stored.strip().lower() in _request_emails(found) else ""


def _invite(person: Person, email: str, by: Any, *, missing: str = NO_STORED_EMAIL) -> str:
    """Einladung per Mail, wenn die Person noch keinen eingerichteten Zugang hat; Hinweis statt Fehler (auch ohne
    Adresse, Grund ``missing``)."""
    user = accounts_services.user_of(person)
    if user is not None and user.is_active and accounts_services.is_set_up(user):
        return ""
    if not email:
        return f"Einladung an {person.display_name} nicht verschickt: {missing}"
    try:
        with transaction.atomic():
            accounts_services.invite(person, email, by)
    except accounts_services.InvitationError as problem:
        return f"Einladung an {person.display_name} nicht verschickt: {problem}"
    return ""


def _record_consents(found: MembershipRequest, person: Person, accepted: set[int | None], by: Any) -> None:
    """Einwilligungen aus dem Antrag eintragen, soweit ihre Mitgliedschaft angenommen ist."""
    entries = {int(entry["template"]): entry for entry in found.consents}
    if not entries:
        return
    templates = {item.pk: item for item in Template.objects.filter(pk__in=entries)}
    versions = {item.pk: item for item in TemplateVersion.objects.filter(pk__in=[e["version"] for e in found.consents])}
    given_on = timezone.localdate(found.confirmed_at or found.created_at)
    for template_id, entry in entries.items():
        template, version = templates.get(template_id), versions.get(int(entry["version"]))
        if template is None or version is None or template.department_id not in accepted:
            continue
        consents.record_application(
            person,
            template,
            version,
            bool(entry["granted"]),
            by,
            given_on,
            given_by=found.submitted_by,
            guardian_name=_guardian_name(found),
        )


NO_MANDATE_NOTE = (
    "Es gibt kein laufendes SEPA-Mandat. Die Bankverbindung lässt sich unter „Mitgliedschaft“ angeben oder als "
    "Mandat von Papier auf der Seite der Person erfassen."
)


def resignation_hint(left_on: date) -> str:
    """Hinweis, wenn eine Person mit erklärtem Austritt als „schon Mitglied“ gilt."""
    return f"Austritt zum {left_on:%d.%m.%Y} erklärt – zurücknehmen unter „Austritte“, falls die Person bleibt."


def _verdict(choice: _Choice) -> str:
    if choice.already:
        return ALREADY_MEMBER_NOTE
    return "angenommen" if choice.accept else "abgelehnt"


def _summary(chosen: list[_Choice]) -> str:
    return ", ".join(
        f"{'Verein' if c.item.department is None else c.item.department.name} {_verdict(c)}" for c in chosen
    )


def _result_address(found: MembershipRequest, person: Person | None) -> str:
    """Adresse für die Ergebnis-Mail (öffentliches Formular): die Kontaktadresse; ist die Person inzwischen
    volljährig, nicht mehr die der erziehungsberechtigten Person, sondern ihre eigene (leer, wenn keine bekannt)."""
    if not found.guardian:
        return found.email
    if person is not None:
        minor = rights.is_minor(person)
        own = person.email
    else:
        minor = is_minor_born(applicant_value(found, "birth_date"))
        own = _text(found.applicant, "email")
    return found.email if minor else own


@own_changes()
def decide(
    found: MembershipRequest,
    *,
    items: dict[int, tuple[bool, date | None, Tariff | None, str]],
    target: Person | None,
    field_choices: dict[str, str],
    guardian_target: Person | None,
    by: Any,
) -> MembershipRequest:
    """Über einen eingegangenen Antrag entscheiden (nur Vereinsleiter, sonst ``PermissionDenied``), je beantragter
    Mitgliedschaft ``items[item_id] = (annehmen, Eintritt, Tarif, Begründung)``: Annehmen mit Eintrittsdatum (Tarif
    änderbar, leer = der beantragte), Ablehnen mit Begründung; Teilannahme möglich.

    Beim Annehmen: Person anlegen bzw. die vorhandene nutzen – unter „Ich“ die bekannte, sonst ``target`` (nur eine
    der ``duplicates``; Felder je ``field_choices`` ``"keep"``/``"take"``, leere werden gefüllt) oder neu. Eine
    Rolle Gast endet, sobald die Vereinsmitgliedschaft begonnen hat (``events.guests.end_guest``). Mitgliedschaften
    (``join_club``/``join_department``, auch ein Wiedereintritt), Tarife, bei Minderjährigen die Vertretung (unter „Ich“
    der Benutzer, sonst ``guardian_target`` aus ``guardian_duplicates`` oder eine neue Person), Einwilligungen der
    angenommenen Mitgliedschaften, SEPA-Mandat und Einladung (Person bzw. Vertreter, ohne eingerichteten Zugang). Fehler
    als ``ValidationError``, dann bleibt alles unverändert. Nach dem Commit: Ergebnis an die Antragsteller, neue
    Mitglieder an die Abteilungsleitung. Hinweise (z. B. Einladung nicht möglich) stehen in ``notes``."""
    if not rights.is_head(by) or is_own_matter(by, found, target, guardian_target):
        raise PermissionDenied
    if found.status != RequestStatus.SUBMITTED or found.decided_at is not None:
        raise ValidationError(ALREADY_DECIDED)
    club = club_membership_of(found.person or target)
    chosen = _choices(found, items, club)
    if target is not None and target.pk not in {person.pk for person in duplicates(found)}:
        raise ValidationError(TARGET_UNKNOWN)
    if guardian_target is not None and guardian_target.pk not in {p.pk for p in guardian_duplicates(found)}:
        raise ValidationError(TARGET_UNKNOWN)
    accepted = [choice for choice in chosen if choice.accept]
    notes: list[str] = []
    now = timezone.now()
    try:
        with transaction.atomic():
            # Doppelklick oder zwei Vereinsleiter zugleich: Nur eine Entscheidung zählt.
            if not MembershipRequest.objects.filter(
                pk=found.pk, status=RequestStatus.SUBMITTED, decided_at__isnull=True
            ).update(decided_at=now, decided_by=by):
                raise ValidationError(ALREADY_DECIDED)
            person = None
            if accepted:
                # Vorher gespeicherte Adresse des Ziels: nur sie kommt für eine Einladung in Frage.
                stored_email = target.email if target is not None and found.person is None else None
                # Beginn der Vereinsmitgliedschaft: die laufende bzw. die jetzt angenommene.
                starts = [club.joined_on] if club is not None else []
                starts += [c.joined_on for c in accepted if c.item.department_id is None and c.joined_on]
                member_now = bool(starts) and min(starts) <= timezone.localdate()
                person = _person_for(found, target, field_choices, by, member_now=member_now)
                _accept(found, person, accepted, guardian_target, by, notes, stored_email)
            for choice in chosen:
                item = choice.item
                item.decision = Decision.ACCEPTED if choice.accept else Decision.REJECTED
                item.joined_on, item.tariff, item.reason = choice.joined_on, choice.tariff, choice.reason
                item.save(update_fields=["decision", "joined_on", "tariff", "reason"])
            if not accepted:
                found.status = RequestStatus.REJECTED
            elif len(accepted) == len(chosen):
                found.status = RequestStatus.ACCEPTED
            else:
                found.status = RequestStatus.PARTLY
            found.person = person or found.person
            found.decided_at, found.decided_by = now, by
            found.reject_reason = "\n".join(dict.fromkeys(c.reason for c in chosen if not c.accept))
            found.save(update_fields=["status", "person", "decided_at", "decided_by", "reject_reason"])
            audit.log(
                Area.MEMBERSHIP,
                "request_decide",
                f"{request_label(found)} entschieden: {_summary(chosen)}",
                actor=by,
                person_id=found.person_id,
            )
            if person is not None and not found.iban_encrypted and mandates.active_of(person) is None:
                notes.append(f"{found.display_name}: {NO_MANDATE_NOTE}")
            for choice in chosen:
                if choice.already and choice.left_on is not None:
                    notes.append(f"{found.display_name}: {resignation_hint(choice.left_on)}")
            address = _result_address(found, person)
            if found.submitted_by is None and not address:
                notes.append(
                    "Ergebnis nicht per Mail verschickt: Die Person ist inzwischen volljährig, und von ihr ist keine "
                    "E-Mail-Adresse bekannt."
                )
            transaction.on_commit(lambda: _send_result(found, chosen, address))
            if person is not None:
                transaction.on_commit(lambda: _notify_heads(found, person, accepted, by))
    except people_services.MembershipError as problem:
        raise ValidationError(str(problem)) from problem
    found.notes = tuple(notes)
    return found


def end_guests_of_new_members(today: date | None = None) -> int:
    """Täglicher Job: Wer über einen Antrag mit späterem Eintritt angenommen wurde, bleibt bis dahin Gast. Hat die
    Vereinsmitgliedschaft begonnen, endet die Rolle Gast (``guests.end_guest``). Liefert die Zahl der Personen."""
    day = today or timezone.localdate()
    persons = Person.objects.filter(
        Q(club_membership__left_on__isnull=True) | Q(club_membership__left_on__gte=day),
        club_membership__joined_on__lte=day,
        role_assignments__kind=RoleKind.GUEST,
        membership_requests__status__in=[RequestStatus.ACCEPTED, RequestStatus.PARTLY],
        membership_requests__decided_at__date__lt=F("club_membership__joined_on"),
    ).distinct()
    count = 0
    for person in persons:
        if guests.end_guest(person, None):
            count += 1
    return count


def end_guests_of_new_members_job() -> None:
    end_guests_of_new_members()


def _accept(
    found: MembershipRequest,
    person: Person,
    accepted: list[_Choice],
    guardian_target: Person | None,
    by: Any,
    notes: list[str],
    stored_email: str | None = None,
) -> None:
    for choice in sorted(accepted, key=lambda c: c.item.department_id is not None):
        department, joined_on = choice.item.department, choice.joined_on
        if joined_on is None:  # pragma: no cover – geprüft in ``_choices``
            raise ValidationError(JOINED_ON_MISSING)
        if choice.already:
            # Schon Vereinsmitglied: kein neuer Eintritt; einen vorhandenen Vereinstarif nicht überschreiben.
            if tariffs.assigned(person, None) is None:
                tariffs.assign(person, None, choice.tariff, by=by, since=joined_on)
            continue
        if department is None:
            people_services.join_club(person, joined_on, by, how=HOW)
        else:
            people_services.join_department(person, department, joined_on, by, how=HOW)
        tariffs.assign(person, department, choice.tariff, by=by, since=joined_on)
    minor = rights.is_minor(person)
    submitter_gone = not found.confirm_token and found.submitted_by is None  # unter „Ich“ gestellt
    if minor and found.guardian and submitter_gone:
        notes.append(SUBMITTER_GONE)
    representative = _representative_for(found, guardian_target, by) if minor and not submitter_gone else None
    if (
        representative is not None
        and not Representation.objects.filter(representative=representative, represented=person).exists()
    ):
        people_services.link_representative(representative, person, by)
    _record_consents(found, person, {choice.item.department_id for choice in accepted}, by)
    if found.iban_encrypted:
        mandates.create_from_request(found, person, by=by)
    if note := _invitation(found, person, minor, representative, guardian_target, stored_email, by):
        notes.append(note)


def _invitation(
    found: MembershipRequest,
    person: Person,
    minor: bool,
    representative: Person | None,
    guardian_target: Person | None,
    stored_email: str | None,
    by: Any,
) -> str:
    """Einladung nach dem Annehmen. Minderjährige: die Vertretung – eine neu angelegte erziehungsberechtigte Person
    an der Kontaktadresse, eine vorhandene nur an ihrer gespeicherten, im Antrag genannten Adresse; ohne Vertretung
    niemand. Sonst die Person: neu angelegt an ihrer Adresse aus dem Antrag, nach dem Zusammenführen nur an der vorher
    gespeicherten, im Antrag genannten Adresse (``stored_email``), unter „Ich“ an der gespeicherten. Liefert einen
    Hinweis oder ``""``."""
    if minor:
        if representative is None:
            return f"Einladung an {person.display_name} nicht verschickt: {NO_REPRESENTATIVE}"
        if guardian_target is not None and representative.pk == guardian_target.pk:
            address = _confirmed_address(guardian_target.email, found)
            return _invite(representative, address, by, missing=EMAIL_NOT_CONFIRMED)
        return _invite(representative, found.email, by)
    if stored_email is not None:
        return _invite(person, _confirmed_address(stored_email, found), by, missing=EMAIL_NOT_CONFIRMED)
    return _invite(person, person.email, by)


def _result_context(found: MembershipRequest, chosen: list[_Choice]) -> dict[str, Any]:
    rows = [
        {
            "where": "im Verein" if c.item.department is None else f"in der Abteilung {c.item.department.name}",
            "accepted": c.accept,
            "already": c.already,
            "left_on": c.left_on,
            "joined_on": c.joined_on,
            "tariff": c.tariff.name,
            "reason": c.reason,
        }
        for c in chosen
    ]
    return {"name": found.display_name, "rows": rows, "accepted": any(c.accept for c in chosen)}


def stay_text(name: str, *, own: bool) -> str:
    """Hinweis bei erklärtem Austritt einer schon bestehenden Mitgliedschaft (Ergebnis an die Antragsteller)."""
    start = "Willst du Mitglied bleiben" if own else f"Soll {name} Mitglied bleiben"
    return f"{start}, wende dich bitte an den Verein, damit der Austritt zurückgenommen wird."


def _send_result(found: MembershipRequest, chosen: list[_Choice], address: str) -> None:
    """Ergebnis an die Antragsteller, ohne Bankdaten: unter „Ich“ als Benachrichtigung (Push-Benachrichtigung, sonst
    Mail), sonst per Mail an ``address`` (``_result_address``; leer: keine Mail)."""
    context = _result_context(found, chosen)
    title = f"Dein Mitgliedsantrag für {found.display_name}"
    user = found.submitted_by
    if user is not None:
        body = "; ".join(
            f"{row['where']} {ALREADY_MEMBER_NOTE}"
            + (f" (Austritt zum {row['left_on']:%d.%m.%Y} erklärt)" if row["left_on"] else "")
            if row["already"]
            else f"{row['where']} angenommen ab {row['joined_on']:%d.%m.%Y}"
            if row["accepted"]
            else f"{row['where']} abgelehnt: {row['reason']}"
            for row in context["rows"]
        )
        own = found.person_id is not None and found.person_id == getattr(user, "person_id", None)
        resigned = any(row["already"] and row["left_on"] for row in context["rows"])
        stay = f" {stay_text(found.display_name, own=own)}" if resigned else ""
        notify(
            user,
            key=f"membership:request:{found.pk}:decided",
            kind=NOTIFICATION_KIND,
            title=title,
            body=f"Entschieden: {body}.{stay}",
            url=reverse("my_membership"),
        )
        return
    if not address:
        return
    to_guardian = bool(found.guardian) and address == found.email
    addressee = found.guardian if to_guardian else found.applicant
    if any(row["already"] and row["left_on"] for row in context["rows"]):
        context["stay"] = stay_text(found.display_name, own=not to_guardian)
    context["greeting"] = accounts_services.greeting(Person(first_name=addressee.get("first_name", "")))
    accounts_services.send_template_mail(title, "membership/email/request_decided", context, address)


def _notify_heads(found: MembershipRequest, person: Person, accepted: list[_Choice], by: Any) -> None:
    """Neue Mitglieder an die Abteilungsleitung der angenommenen Abteilungen (ohne den Handelnden)."""
    url = reverse("people:detail", args=[person.pk])
    skipped = getattr(by, "pk", None)
    for choice in accepted:
        department, joined_on = choice.item.department, choice.joined_on
        if department is None or joined_on is None:
            continue
        heads = get_user_model().objects.filter(
            person__role_assignments__kind=RoleKind.DEPARTMENT_HEAD,
            person__role_assignments__department=department,
            is_active=True,
        )
        for user in heads.distinct().order_by("pk"):
            if user.pk == skipped:
                continue
            notify(
                user,
                key=f"membership:new:{found.pk}:{department.pk}:{user.pk}",
                kind=NOTIFICATION_KIND,
                title=f"Neues Mitglied in {department.name}",
                body=f"{person.display_name} ist ab {joined_on:%d.%m.%Y} Mitglied der Abteilung {department.name}.",
                url=url,
                mail_prefix=department.name,
                department=department,
            )


# Auskunft (``privacy.export.collect``)


def _moment(value: Any) -> str | None:
    return timezone.localtime(value).isoformat() if value else None


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def _where(department: Department | None) -> str:
    return "Verein" if department is None else f"Abteilung {department.name}"


def _who(user: Any) -> str | None:
    if user is None:
        return None
    person = getattr(user, "person", None)
    return person.display_name if person is not None else user.email


def person_emails(person: Person) -> set[str]:
    """E-Mail-Adressen der Person und ihres Benutzers (klein geschrieben); eine Abfrage."""
    users = get_user_model().objects.filter(person=person).values_list("email", flat=True)
    return {value.strip().lower() for value in (person.email, *users) if value and value.strip()}


def email_q(addresses: Iterable[str]) -> Q:
    """Anträge, deren Kontaktadresse, Angaben zur Person oder erziehungsberechtigte Person eine der Adressen trägt
    (ohne Adressen: keine)."""
    found = Q(pk__in=[])
    for address in addresses:
        found |= Q(email__iexact=address) | Q(applicant__email__iexact=address) | Q(guardian__email__iexact=address)
    return found


def requests_by_email(person: Person) -> QuerySet[MembershipRequest]:
    """Anträge ohne Person (öffentliches Formular, nicht angenommen) mit einer E-Mail-Adresse der Person, außer
    offenen (über die entscheidet die Vereinsleitung noch): Sie gehen beim Löschen der Person mit. Zwei Abfragen
    (Adressen, dann die Anträge beim Auswerten)."""
    rows = MembershipRequest.objects.filter(email_q(person_emails(person)), person__isnull=True)
    return rows.exclude(status=RequestStatus.SUBMITTED, decided_at__isnull=True)


def clear_submitter_data(user: Any) -> int:
    """Beim Löschen einer Person: In Anträgen, die ihr Benutzer unter „Ich“ für andere gestellt hat, die Angaben zu
    ihr als erziehungsberechtigter Person und die Kontaktadresse leeren (die eigenen gehen mit der Person). Beim
    Annehmen entsteht daraus dann weder Vertretung noch Einladung. Liefert die Zahl der Anträge."""
    return MembershipRequest.objects.filter(submitted_by=user).update(guardian=None, email="")


def open_requests_by_email(person: Person) -> QuerySet[MembershipRequest]:
    """Offene Anträge ohne Person mit einer E-Mail-Adresse der Person: Sie bleiben beim Löschen der Person stehen."""
    rows = MembershipRequest.objects.filter(email_q(person_emails(person)), person__isnull=True)
    return rows.filter(status=RequestStatus.SUBMITTED, decided_at__isnull=True)


def _labelled(values: dict[str, Any] | None, names: Sequence[str]) -> dict[str, Any] | None:
    if not values:
        return None
    labels = audit.labels_for(Person, names)
    result: dict[str, Any] = {}
    for name in names:
        value = values.get(name)
        if name == "gender":
            value = Gender(value).label if value in Gender.values else ""
        result[labels[name]] = _iso(value) if value not in (None, "") else ""
    return result


def _request_bank(found: MembershipRequest, full_iban: bool) -> dict[str, Any] | None:
    if not found.iban_encrypted:
        return None
    try:
        holder, iban = found.bank()
    except crypto.DecryptError:
        holder = iban = BANK_UNREADABLE
    else:
        iban = iban if full_iban else mask_iban(iban)
    return {
        "Kontoinhaber": holder,
        "IBAN": iban,
        "BIC": found.bic,
        "Erteilt am": _moment(found.mandate_agreed_at),
        "Mandatstext": found.mandate_text,
    }


def _request_export(
    found: MembershipRequest, own: bool, mine: set[str], templates: dict[int, str], full_iban: bool
) -> dict[str, Any]:
    """Ein Antrag in der Auskunft. ``own``: der Antrag gehört zur Person (alles, mit Bankdaten). Sonst ist er über eine
    E-Mail-Adresse zugeordnet: nur die Angaben, die die Person betreffen, nie Bankdaten."""

    def matches(value: Any) -> bool:
        return bool(value) and str(value).strip().lower() in mine

    applicant_email = (found.applicant or {}).get("email")
    guardian_email = (found.guardian or {}).get("email")
    shows_applicant = own or matches(applicant_email) or (not found.guardian and matches(found.email))
    shows_guardian = own or matches(guardian_email)
    data: dict[str, Any] = {
        "Beantragt für": found.display_name,
        "Stand": found.get_status_display(),
        "Angelegt": _moment(found.created_at),
        "Bestätigt": _moment(found.confirmed_at),
        "Gestellt von": _who(found.submitted_by) or "Antragsformular",
        "Kontaktadresse": found.email if (own or matches(found.email)) else None,
        "Angaben zur Person": _labelled(found.applicant, APPLICANT_FIELDS) if shows_applicant else None,
        "Erziehungsberechtigte Person": _labelled(found.guardian, GUARDIAN_FIELDS) if shows_guardian else None,
        "Beantragte Mitgliedschaften": [
            {
                "Mitgliedschaft": _where(item.department),
                "Tarif": item.tariff.name,
                "Entscheidung": item.get_decision_display(),
                "Eintritt": _iso(item.joined_on),
                "Begründung": item.reason,
            }
            for item in found.items.all()
        ],
        "Entschieden am": _moment(found.decided_at),
        "Entschieden von": _who(found.decided_by),
        "Begründung der Ablehnung": found.reject_reason,
        "Einwilligungen": [
            {"Vorlage": templates.get(int(entry["template"]), "–"), "Eingewilligt": bool(entry["granted"])}
            for entry in (found.consents if own else [])
        ],
        "SEPA-Mandat im Antrag": found.mandate_agreed_at is not None,
        "SEPA-Mandat": _request_bank(found, full_iban) if own else None,
        "Reduziert auf die Entscheidung am": _moment(found.reduced_at),
    }
    return data


def _mandate_export(mandate: Any, full_iban: bool) -> dict[str, Any]:
    try:
        holder, iban = mandate.bank()
    except crypto.DecryptError:
        holder = iban = BANK_UNREADABLE
    else:
        iban = iban if full_iban else mask_iban(iban)
    return {
        "Mandatsreferenz": mandate.reference,
        "Art": mandate.get_kind_display(),
        "Erteilt am": _iso(mandate.granted_on),
        "Kontoinhaber": holder,
        "IBAN": iban,
        "BIC": mandate.bic,
        "Mandatstext": mandate.text,
        "Beendet am": _iso(mandate.ended_on),
        "Grund für das Ende": mandate.ended_reason,
        "Zur Kenntnis genommen": _moment(mandate.acknowledged_at),
        "Angelegt": _moment(mandate.created_at),
    }


def has_bank_data(person: Person) -> bool:
    """Gibt es Bankdaten der Person (Mandat oder Antrag zur Person mit IBAN)? Eine Abfrage."""
    from .models import Mandate

    mandates_q = Mandate.objects.filter(person=person)
    requests_q = MembershipRequest.objects.filter(person=person).exclude(iban_encrypted="")
    return mandates_q.exists() or requests_q.exists()


def export_person(person: Person, *, full_iban: bool) -> dict[str, Any]:
    """Mitgliedschaft der Person für die Auskunft (``privacy.export.collect``): Mitgliedsanträge (zur Person und über
    eine ihrer E-Mail-Adressen zugeordnete), Austritte, Tarife und SEPA-Mandate. Bankdaten nur aus den eigenen
    Mandaten und Anträgen zur Person; ``full_iban`` (``rights.can_see_full_iban``) zeigt die IBAN vollständig, sonst
    maskiert; nicht lesbare Bankdaten als Hinweis. Feste Zahl Abfragen."""
    from .models import Mandate, Resignation, TariffAssignment

    mine = person_emails(person)
    requests = list(
        MembershipRequest.objects.filter(Q(person=person) | email_q(mine))
        .select_related("person", "submitted_by__person", "decided_by__person")
        .prefetch_related(Prefetch("items", queryset=RequestItem.objects.select_related("department", "tariff")))
        .order_by("created_at", "pk")
    )
    ids = {int(entry["template"]) for found in requests if found.person_id == person.pk for entry in found.consents}
    templates = dict(Template.objects.filter(pk__in=sorted(ids)).values_list("pk", "name")) if ids else {}
    resignations = (
        Resignation.objects.filter(person=person)
        .select_related("department", "declared_by__person")
        .order_by("created_at", "pk")
    )
    assignments = (
        TariffAssignment.objects.filter(person=person).select_related("department", "tariff").order_by("since", "pk")
    )
    found_mandates = Mandate.objects.filter(person=person).order_by("granted_on", "pk")
    # Beendete Abteilungen eines Austritts sind Zeiten der Person selbst: eine Abfrage, auch ohne Austritt.
    periods = dict(DepartmentMembership.objects.filter(person=person).values_list("pk", "department__name").order_by())
    return {
        "Mitgliedsanträge": [
            _request_export(found, found.person_id == person.pk, mine, templates, full_iban) for found in requests
        ],
        "Austritte": [
            {
                "Mitgliedschaft": _where(row.department),
                "Eingang": _iso(row.received_on),
                "Austritt zum": _iso(row.left_on),
                "Mitglied seit": _iso(row.joined_on),
                "Erklärt von": _who(row.declared_by),
                "Von der Vereinsleitung eingetragen": row.by_head,
                "Erklärt am": _moment(row.created_at),
                "Zurückgenommen": _moment(row.withdrawn_at),
                "Zur Kenntnis genommen": _moment(row.acknowledged_at),
                # Als Text, nicht als Liste: sonst stellt die Auskunft die Austritte nicht als Tabelle dar.
                "Beendete Abteilungen": ", ".join(
                    periods[entry["id"]] for entry in row.ended_departments or [] if entry.get("id") in periods
                )
                or None,
            }
            for row in resignations
        ],
        "Tarife": [
            {
                "Mitgliedschaft": _where(row.department),
                "Tarif": row.tariff.name,
                "Betrag": str(row.tariff.amount),
                "Zahlungsrhythmus": row.tariff.get_interval_display(),
                "Seit": _iso(row.since),
            }
            for row in assignments
        ],
        "SEPA-Mandate": [_mandate_export(mandate, full_iban) for mandate in found_mandates],
    }
