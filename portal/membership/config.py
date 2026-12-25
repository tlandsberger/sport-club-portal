"""Einstellungen der Mitgliedschaft ändern: Gläubiger-ID und Mandatstext (Reiter „SEPA“), „Mitgliedsanträge
annehmen“ und „Alter für Tarife“ (Reiter „Einstellungen“). Rechte prüfen die Views (``rights.is_head``)."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.db import transaction

from portal.club import services as club_services
from portal.club.models import Club
from portal.core import audit
from portal.core.models import Area

from .models import DEFAULT_MANDATE_TEXT, AgeMode, MembershipSettings, NoticeRule, Tariff

__all__ = ["DEFAULT_MANDATE_TEXT"]

PLACEHOLDERS = ("{Verein}", "{Gläubiger-ID}", "{Mandatsreferenz}")
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")

MISSING_CREDITOR_ID = "Trag zuerst die Gläubiger-ID ein (Reiter „SEPA“)."
MISSING_CLUB_TARIFF = "Leg zuerst mindestens einen aktiven Vereinstarif an (Reiter „Tarife“)."
MISSING_PRIVACY_URL = (
    "Es fehlt die Adresse der Datenschutzerklärung. Sie trägt der Vereinsadministrator unter „Einstellungen“ im Reiter "
    "„Allgemein“ ein."
)
MISSING_NOTICE_RULE = "Speichere zuerst die Kündigungsregeln des Vereins (Reiter „Kündigungsregeln“)."
MISSING_MAIL = (
    "Der E-Mail-Versand ist noch nicht eingerichtet. Das macht der Vereinsadministrator unter „E-Mail-Versand“."
)
MISSING_MAIL_UNREADABLE = (
    "Das Passwort für den E-Mail-Versand ist nicht lesbar (Geheimschlüssel geändert). Der Vereinsadministrator "
    "trägt es unter „E-Mail-Versand“ neu ein."
)

_CREDITOR_ID = re.compile(r"^DE[0-9]{2}[A-Z0-9]{3}[0-9]{11}$")


def normalize_creditor_id(raw: str) -> str:
    """Gläubiger-ID ohne Leerzeichen in Großbuchstaben; geprüft werden das deutsche Format (``DE``, zwei
    Prüfziffern, drei Zeichen Geschäftsbereichskennung, elf Ziffern) und die Prüfziffern (ISO 7064, mod 97 über die
    nationale Kennung ohne Geschäftsbereich). Leer bleibt leer."""
    value = "".join(raw.split()).upper()
    if not value:
        return ""
    if not _CREDITOR_ID.match(value):
        raise ValidationError(
            "Die Gläubiger-ID hat 18 Zeichen: DE, zwei Prüfziffern, drei Zeichen Geschäftsbereich (meist ZZZ) und elf "
            "Ziffern."
        )
    digits = "".join(str(int(char, 36)) for char in value[7:] + value[:4])
    if int(digits) % 97 != 1:
        raise ValidationError("Die Prüfziffern der Gläubiger-ID stimmen nicht. Bitte prüf die Eingabe.")
    return value


def validate_mandate_text(text: str) -> None:
    if not text.strip():
        raise ValidationError("Der Mandatstext darf nicht leer sein.")
    unknown = sorted({found for found in _PLACEHOLDER.findall(text) if found not in PLACEHOLDERS})
    if unknown:
        raise ValidationError(
            f"Unbekannter Platzhalter: {', '.join(unknown)}. Erlaubt sind {{Verein}}, {{Gläubiger-ID}} und "
            "{Mandatsreferenz}."
        )


def render_mandate_text(text: str, *, creditor_id: str, club_name: str, reference: str) -> str:
    """Mandatstext mit eingesetzten Platzhaltern (Schnappschuss beim Mandat)."""
    values = {"{Verein}": club_name, "{Gläubiger-ID}": creditor_id, "{Mandatsreferenz}": reference}
    return _PLACEHOLDER.sub(lambda match: values.get(match.group(0), match.group(0)), text)


def missing_prerequisites() -> list[str]:
    """Was fehlt, damit „Mitgliedsanträge annehmen“ eingeschaltet werden kann bzw. das Formular offen ist:
    Gläubiger-ID, ein aktiver Vereinstarif, die Adresse der Datenschutzerklärung des Vereins, gespeicherte
    Kündigungsregeln des Vereins und ein eingerichteter Mail-Versand mit lesbarem Passwort (sonst kämen weder
    Bestätigungslink noch Ergebnis an)."""
    missing = []
    if not MembershipSettings.load().creditor_id:
        missing.append(MISSING_CREDITOR_ID)
    if not Tariff.objects.filter(department__isnull=True, is_active=True).exists():
        missing.append(MISSING_CLUB_TARIFF)
    if not Club.load().privacy_url:
        missing.append(MISSING_PRIVACY_URL)
    if not NoticeRule.objects.filter(department__isnull=True).exists():
        missing.append(MISSING_NOTICE_RULE)
    if club_services.mail_password_unreadable():
        missing.append(MISSING_MAIL_UNREADABLE)
    elif club_services.mail_needs_setup() and not django_settings.DEBUG:
        # Im Entwicklungsmodus gehen Mails ohne Einrichtung auf die Konsole (``club.mail``).
        missing.append(MISSING_MAIL)
    return missing


def accepting() -> bool:
    """Nimmt das Portal Mitgliedsanträge an? „Mitgliedsanträge annehmen“ an und alle Voraussetzungen erfüllt."""
    return MembershipSettings.load().accepting and not missing_prerequisites()


def _save(settings: MembershipSettings, before: dict[str, Any], fields: list[str], *, by: Any) -> None:
    changes = audit.diff(before, audit.snapshot(settings, fields), audit.labels_for(MembershipSettings, fields))
    if not changes:
        return
    settings.save()
    audit.log(
        Area.MEMBERSHIP, "settings_change", "Einstellungen der Mitgliedschaft geändert", actor=by, changes=changes
    )


@transaction.atomic
def save_settings(*, accepting: bool, age_mode: str, by: Any) -> MembershipSettings:
    """„Mitgliedsanträge annehmen“ und „Alter für Tarife“. Einschalten nur ohne fehlende Voraussetzungen
    (``ValidationError`` mit je einer Meldung); Ausschalten geht immer."""
    if age_mode not in AgeMode.values:
        raise ValidationError("Bitte wähle, wie das Alter für Tarife bestimmt wird.")
    settings = MembershipSettings.load()
    if accepting and not settings.accepting and (missing := missing_prerequisites()):
        raise ValidationError(missing)
    fields = ["accepting", "age_mode"]
    before = audit.snapshot(settings, fields)
    settings.accepting, settings.age_mode = accepting, age_mode
    _save(settings, before, fields, by=by)
    return settings


@transaction.atomic
def save_sepa(*, creditor_id: str, mandate_text: str, by: Any) -> MembershipSettings:
    """Gläubiger-ID (geprüft, siehe ``normalize_creditor_id``) und Mandatstext (nur bekannte Platzhalter). Solange
    Mitgliedsanträge angenommen werden, bleibt die Gläubiger-ID Pflicht."""
    settings = MembershipSettings.load()
    value = normalize_creditor_id(creditor_id)
    if not value and settings.accepting:
        raise ValidationError("Solange Mitgliedsanträge angenommen werden, ist die Gläubiger-ID nötig.")
    validate_mandate_text(mandate_text)
    fields = ["creditor_id", "mandate_text"]
    before = audit.snapshot(settings, fields)
    settings.creditor_id, settings.mandate_text = value, mandate_text.strip()
    _save(settings, before, fields, by=by)
    return settings
