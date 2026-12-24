"""Prüfung und Anzeige von Bankdaten (Mitgliedsantrag, später Bankverbindung unter „Meine Daten“ und Mandate von
Papier): IBAN nach ISO 13616 (Länderlänge und Prüfziffer, mod 97), BIC im SWIFT-Format, Maske „•••• 1234“."""

from __future__ import annotations

import re

from django.core.exceptions import ValidationError

# Länge der IBAN je Land (IBAN-Register von SWIFT).
IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BI": 27,
    "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DJ": 27, "DK": 18, "DO": 28,
    "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FK": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23,
    "GL": 18, "GR": 27, "GT": 28, "HN": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23, "IS": 26,
    "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20, "LV": 21,
    "LY": 25, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MN": 20, "MR": 27, "MT": 31, "MU": 30, "NI": 28,
    "NL": 18, "NO": 15, "OM": 23, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22,
    "RU": 33, "SA": 24, "SC": 31, "SD": 18, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "SO": 23, "ST": 25,
    "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20, "YE": 30,
}  # fmt: skip

IBAN_INVALID = "Das ist keine gültige IBAN. Bitte prüf die Eingabe."
IBAN_COUNTRY = "Diese IBAN kennen wir nicht: Die ersten beiden Zeichen müssen ein Land angeben, z. B. DE."
IBAN_CHECKSUM = "Die Prüfziffer der IBAN stimmt nicht. Bitte prüf die Eingabe."
BANK_UNREADABLE = "Bankdaten nicht lesbar (Geheimschlüssel geändert)"
BIC_INVALID = "Die BIC hat 8 oder 11 Zeichen, z. B. MARKDEF1100."

_IBAN = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]+$")
_BIC = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")


def _compact(raw: str) -> str:
    return "".join(raw.split()).upper()


def normalize_iban(raw: str) -> str:
    """IBAN ohne Leerzeichen in Großbuchstaben, geprüft auf Länderlänge und Prüfziffer (ISO 13616, mod 97);
    sonst ``ValidationError``."""
    value = _compact(raw)
    if not _IBAN.match(value):
        raise ValidationError(IBAN_INVALID)
    length = IBAN_LENGTHS.get(value[:2])
    if length is None:
        raise ValidationError(IBAN_COUNTRY)
    if len(value) != length:
        raise ValidationError(f"Eine IBAN aus {value[:2]} hat {length} Zeichen. Bitte prüf die Eingabe.")
    digits = "".join(str(int(char, 36)) for char in value[4:] + value[:4])
    if int(digits) % 97 != 1:
        raise ValidationError(IBAN_CHECKSUM)
    return value


def normalize_bic(raw: str) -> str:
    """BIC ohne Leerzeichen in Großbuchstaben (8 oder 11 Zeichen); leer bleibt leer."""
    value = _compact(raw)
    if value and not _BIC.match(value):
        raise ValidationError(BIC_INVALID)
    return value


def mask_iban(iban: str) -> str:
    """Maske mit den letzten vier Stellen: „•••• 1234“."""
    return f"•••• {iban[-4:]}" if iban else ""


def format_iban(iban: str) -> str:
    """IBAN in Vierergruppen zum Lesen."""
    return " ".join(iban[index : index + 4] for index in range(0, len(iban), 4))
