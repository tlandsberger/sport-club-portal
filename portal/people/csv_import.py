"""CSV-Import von Personen mit Vereins- und Abteilungsmitgliedschaften und Abteilungsfeldern.

Ablauf: Datei lesen (``read_csv``), Spalten zuordnen (``suggest_mapping``), prüfen (``plan_import``), übernehmen
(``apply_import``). Regeln:

- Datumsangaben nur als ``TT.MM.JJJJ`` oder ``JJJJ-MM-TT``.
- Eine Zeile mit bekannter Person (Mitgliedsnummer, sonst Name und Geburtsdatum) aktualisiert sie: Nur zugeordnete,
  nicht leere Zellen überschreiben. Bestehende Mitgliedschaften werden nicht doppelt angelegt. Ohne Geburtsdatum
  zählt der Name nur, wenn genau eine vorhandene Person so heißt und ebenfalls kein Geburtsdatum hat; sonst entsteht
  eine neue Person (Warnung in der Vorschau).
- Zeilen mit Fehlern werden übersprungen, alle anderen in einer Transaktion übernommen. Der Import löscht nie.
- Zeilennummern zählen ab 1 inklusive Kopfzeile.
"""

from __future__ import annotations

import csv
import io
import re
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone

from portal.club.models import Department
from portal.club.services import active_departments

from . import fields as field_values
from . import services
from .models import ClubMembership, DepartmentMembership, DepartmentProfile, FieldDefinition, FieldType, Gender, Person

if TYPE_CHECKING:
    from portal.accounts.models import User

MAX_BYTES = 2 * 1024 * 1024
PERSON_FIELDS = (*Person.CORE_FIELDS, *Person.CONTACT_FIELDS)
HOW = "Import"

# Zuordnungsziele ohne Abteilungsfelder; Bezeichnung für Oberfläche und Meldungen.
TARGETS: dict[str, str] = {
    **{name: str(getattr(Person._meta.get_field(name), "verbose_name", name)) for name in PERSON_FIELDS},
    "member_number": "Mitgliedsnummer",
    "club_joined_on": "Eintritt in den Verein",
    "departments": "Abteilungen",
}

# Überschriften (normalisiert), die einem Ziel zugeordnet werden.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "first_name": ("vorname",),
    "last_name": ("nachname", "familienname", "name"),
    "birth_date": ("geburtsdatum", "geboren", "geburtstag"),
    "gender": ("geschlecht",),
    "street": ("strasse", "strassehausnummer", "strasseundhausnummer", "anschrift"),
    "postal_code": ("postleitzahl", "plz"),
    "city": ("ort", "stadt", "wohnort"),
    "country": ("land",),
    "email": ("email", "emailadresse", "mail"),
    "phone": ("telefon", "telefonnummer", "mobil", "handy"),
    "member_number": ("mitgliedsnummer", "mitgliedsnr", "mitgliednr", "mitgliedsnum", "nr", "nummer"),
    "club_joined_on": ("eintritt", "eintrittsdatum", "vereinseintritt", "mitgliedseit"),
    "departments": ("abteilung", "abteilungen"),
}

GENDER_WORDS = {
    "w": Gender.FEMALE,
    "weiblich": Gender.FEMALE,
    "m": Gender.MALE,
    "maennlich": Gender.MALE,
    "männlich": Gender.MALE,
    "d": Gender.DIVERSE,
    "divers": Gender.DIVERSE,
}

_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_GERMAN = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")


class CsvError(ValueError):
    """Die Datei lässt sich nicht lesen; die Meldung ist für Benutzer gedacht."""


ENCODING_ERROR = "Datei enthält Zeichen, die weder UTF-8 noch Windows-1252 sind."


def read_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    """Kopfzeile und Zeilen. BOM wird entfernt, Zeichensatz UTF-8, sonst Windows-1252 (cp1252); passt keiner, gibt
    es ``CsvError``. Trennzeichen ``;`` oder ``,``."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            raise CsvError(ENCODING_ERROR) from None
    if not text.strip():
        return [], []
    delimiter = _delimiter(text)
    table = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    return table[0], table[1:]


def _delimiter(text: str) -> str:
    """Das Trennzeichen, das in der ersten Zeile (Anführungszeichen beachtet) mehr Spalten ergibt; bei Gleichstand
    ``;`` (in deutschen Tabellenprogrammen üblich)."""
    counts = {}
    for candidate in (";", ","):
        first = next(csv.reader(io.StringIO(text), delimiter=candidate), [])
        counts[candidate] = len(first)
    return "," if counts[","] > counts[";"] else ";"


# Hochgeladene Datei zwischen den Schritten: als Datei unter ``settings.IMPORT_DIR``, die Sitzung hält nur das
# Kennzeichen. Gelöscht beim Abschluss, beim Abbrechen und spätestens nach einem Tag (``cleanup_uploads``).

UPLOAD_KEEP = timedelta(days=1)
_TOKEN = re.compile(r"^[0-9a-f]{32}$")


def _upload_path(token: str) -> Path | None:
    if not _TOKEN.match(token or ""):
        return None
    return Path(settings.IMPORT_DIR) / f"{token}.csv"


def store_upload(data: bytes) -> str:
    """Datei ablegen; liefert das Kennzeichen für die Sitzung."""
    token = secrets.token_hex(16)
    path = Path(settings.IMPORT_DIR) / f"{token}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o600)
    return token


def has_upload(token: str) -> bool:
    """Gibt es die abgelegte Datei noch?"""
    path = _upload_path(token)
    return path is not None and path.is_file()


def load_upload(token: str) -> bytes | None:
    """Inhalt der abgelegten Datei, ``None`` wenn es sie nicht (mehr) gibt."""
    path = _upload_path(token)
    if path is None or not path.is_file():
        return None
    return path.read_bytes()


def delete_upload(token: str) -> None:
    path = _upload_path(token)
    if path is not None:
        path.unlink(missing_ok=True)


def cleanup_uploads_job() -> None:
    """Für den Zeitplaner (``register_daily``)."""
    cleanup_uploads()


def cleanup_uploads(now: datetime | None = None) -> int:
    """Abgelegte Dateien, die älter als einen Tag sind, löschen (nächtlicher Job); liefert die Anzahl."""
    folder = Path(settings.IMPORT_DIR)
    if not folder.is_dir():
        return 0
    limit = ((now or timezone.now()) - UPLOAD_KEEP).timestamp()
    count = 0
    for path in folder.glob("*.csv"):
        if path.stat().st_mtime < limit:
            path.unlink(missing_ok=True)
            count += 1
    return count


def _norm(text: str) -> str:
    text = text.casefold().replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]", "", text)


def field_targets() -> list[tuple[str, str]]:
    """Ziele für jedes aktive Abteilungsfeld: Schlüssel ``field:<dept_pk>:<key>``, Bezeichnung mit Abteilung."""
    result = []
    for department in active_departments():
        for definition in department.fields.filter(is_active=True):
            result.append((f"field:{department.pk}:{definition.key}", f"{definition.label} ({department})"))
    return result


def targets() -> list[tuple[str, str]]:
    """Alle Zuordnungsziele (Schlüssel, Bezeichnung) in Anzeigereihenfolge."""
    return [*TARGETS.items(), *field_targets()]


def suggest_mapping(headers: list[str]) -> dict[int, str]:
    """Spalte → Ziel nach ähnlichen Überschriften; jedes Ziel höchstens einmal."""
    by_name: dict[str, str] = {}
    for key, words in SYNONYMS.items():
        for word in words:
            by_name.setdefault(word, key)
    label_counts: dict[str, list[str]] = {}
    full: dict[str, str] = {}
    for key, label in field_targets():
        _, dept_pk, field_key = key.split(":", 2)
        definition = FieldDefinition.objects.get(department_id=dept_pk, key=field_key)
        label_counts.setdefault(_norm(definition.label), []).append(key)
        full[_norm(label)] = key
    mapping: dict[int, str] = {}
    used: set[str] = set()
    for index, header in enumerate(headers):
        name = _norm(header)
        found = full.get(name) or (label_counts[name][0] if len(label_counts.get(name, [])) == 1 else None)
        target = found or by_name.get(name)
        if target and target not in used:
            mapping[index] = target
            used.add(target)
    return mapping


def parse_date(text: str) -> date | None:
    """``TT.MM.JJJJ`` oder ``JJJJ-MM-TT``; sonst (oder bei unmöglichem Datum) ``None``."""
    text = text.strip()
    try:
        if match := _GERMAN.match(text):
            day, month, year = match.groups()
        elif match := _ISO.match(text):
            year, month, day = match.groups()
        else:
            return None
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


@dataclass
class PlannedRow:
    number: int
    name: str
    person: Person | None
    data: dict[str, Any] = field(default_factory=dict)
    member_number: str | None = None
    club_joined_on: date | None = None
    departments: list[Department] = field(default_factory=list)
    field_values: dict[int, dict[str, Any]] = field(default_factory=dict)
    changes: list[str] = field(default_factory=list)

    def merge(self, other: PlannedRow) -> None:
        """Spätere Zeile derselben Person: nicht leere Werte überschreiben."""
        self.data.update(other.data)
        self.member_number = other.member_number or self.member_number
        self.club_joined_on = other.club_joined_on or self.club_joined_on
        for department in other.departments:
            if department not in self.departments:
                self.departments.append(department)
        for pk, values in other.field_values.items():
            self.field_values.setdefault(pk, {}).update(values)


@dataclass
class ImportPlan:
    creates: list[PlannedRow] = field(default_factory=list)
    updates: list[PlannedRow] = field(default_factory=list)
    errors: list[tuple[int, str]] = field(default_factory=list)
    notes: list[tuple[int, str]] = field(default_factory=list)
    # Zeilen, die übernommen werden, aber geprüft werden sollten (z. B. ohne Geburtsdatum neu angelegt)
    warnings: list[tuple[int, str]] = field(default_factory=list)


NO_BIRTH_DATE_WARNING = "Ohne Geburtsdatum: wird neu angelegt, auch wenn es die Person schon gibt."


@dataclass
class ImportResult:
    created: int = 0
    updated: int = 0


def _cell(row: list[str], index: int) -> str:
    return row[index].strip() if index < len(row) else ""


def _name_key(first: str, last: str) -> tuple[str, str]:
    return first.strip().casefold(), last.strip().casefold()


@dataclass
class _Lookup:
    """Alles, was die Zeilenprüfung aus der Datenbank braucht, einmal geladen (konstant viele Abfragen). Personen nur,
    soweit sie zu Mitgliedsnummern oder Namen der Datei passen."""

    departments: dict[str, Department]
    single: Department | None
    definitions: dict[str, FieldDefinition]
    persons: dict[int, Person]
    by_number: dict[str, Person]
    by_name: dict[tuple[str, str, date], list[Person]]
    # Personen ohne Geburtsdatum je Name, für Zeilen ohne Geburtsdatum
    by_name_without_birth: dict[tuple[str, str], list[Person]]
    memberships: dict[int, ClubMembership]
    active_departments: dict[int, set[int]]
    today: date


def _sqlite_lower(text: str) -> str:
    """Wie ``LOWER()`` in SQLite: nur ASCII-Buchstaben werden klein."""
    return "".join(char.lower() if char.isascii() else char for char in text)


def _chunks(values: list[str], size: int = 500) -> list[list[str]]:
    return [values[i : i + size] for i in range(0, len(values), size)]


def _candidate_persons(mapping: dict[int, str], rows: list[list[str]]) -> tuple[list[Person], list[ClubMembership]]:
    """Personen, die zu den Mitgliedsnummern oder Nachnamen der Datei passen könnten, samt deren Mitgliedschaften.

    Nachnamen werden in der Datenbank grob vorgefiltert (``LOWER`` von SQLite kennt nur ASCII, deshalb mit
    mehreren Schreibweisen); den genauen Vergleich macht ``_match_person``."""
    columns = {target: index for index, target in mapping.items()}
    numbers: set[str] = set()
    last_names: set[str] = set()
    for row in rows:
        if "member_number" in columns and (number := _cell(row, columns["member_number"])):
            numbers.add(number)
        if "last_name" in columns and (last := _cell(row, columns["last_name"])):
            spellings = {last, last.replace("ß", "ss"), last.replace("ss", "ß").replace("SS", "ß")}
            for spelling in spellings:
                for variant in (spelling, spelling.casefold(), spelling.upper(), spelling.title()):
                    last_names.add(_sqlite_lower(variant))
    person_ids: set[int] = set()
    for chunk in _chunks(sorted(numbers)):
        person_ids.update(ClubMembership.objects.filter(member_number__in=chunk).values_list("person_id", flat=True))
    for chunk in _chunks(sorted(last_names)):
        person_ids.update(
            Person.objects.annotate(last_lower=Lower(Trim("last_name")))
            .filter(last_lower__in=chunk)
            .values_list("pk", flat=True)
        )
    persons: list[Person] = []
    memberships: list[ClubMembership] = []
    for chunk in _chunks(sorted(person_ids)):  # type: ignore[arg-type]
        persons.extend(Person.objects.filter(pk__in=chunk))
        memberships.extend(ClubMembership.objects.filter(person_id__in=chunk))
    return persons, memberships


def _build_lookup(mapping: dict[int, str], rows: list[list[str]]) -> _Lookup:
    today = timezone.localdate()
    departments = list(active_departments())
    definitions: dict[str, FieldDefinition] = {}
    wanted = {key for key in mapping.values() if key.startswith("field:")}
    if wanted:
        for definition in FieldDefinition.objects.filter(is_active=True, department__in=departments).prefetch_related(
            "options"
        ):
            key = f"field:{definition.department_id}:{definition.key}"
            if key in wanted:
                definitions[key] = definition
    candidates, membership_rows = _candidate_persons(mapping, rows)
    persons = {person.pk: person for person in candidates}
    memberships = {m.person_id: m for m in membership_rows}
    by_number = {m.member_number: persons[m.person_id] for m in memberships.values() if m.member_number}
    by_name: dict[tuple[str, str, date], list[Person]] = {}
    by_name_without_birth: dict[tuple[str, str], list[Person]] = {}
    for person in persons.values():
        name_key = _name_key(person.first_name, person.last_name)
        if person.birth_date is not None:
            by_name.setdefault((*name_key, person.birth_date), []).append(person)
        else:
            by_name_without_birth.setdefault(name_key, []).append(person)
    active: dict[int, set[int]] = {}
    for chunk in _chunks(sorted(persons)):  # type: ignore[arg-type]
        memberships_today = DepartmentMembership.objects.filter(person_id__in=chunk, joined_on__lte=today).filter(
            Q(left_on__isnull=True) | Q(left_on__gte=today)
        )
        for person_id, department_id in memberships_today.values_list("person_id", "department_id"):
            active.setdefault(person_id, set()).add(department_id)
    return _Lookup(
        departments={d.name.casefold(): d for d in departments},
        single=departments[0] if len(departments) == 1 else None,
        definitions=definitions,
        persons=persons,
        by_number=by_number,
        by_name=by_name,
        by_name_without_birth=by_name_without_birth,
        memberships=memberships,
        active_departments=active,
        today=today,
    )


def _choice_id(definition: FieldDefinition, text: str) -> int | None:
    for option in definition.options.all():
        if option.label.casefold() == text.casefold():
            return option.pk
    return None


def _field_value(definition: FieldDefinition, text: str) -> Any:
    """Zelle → gespeicherter Wert; ``ValidationError`` mit Meldung. Auswahlwerte werden an den vorgeladenen Optionen
    geprüft, der Rest über ``clean_value``."""
    if definition.type in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
        parts = [text] if definition.type == FieldType.CHOICE else [p.strip() for p in text.split(",") if p.strip()]
        ids = []
        for part in parts:
            pk = _choice_id(definition, part)
            if pk is None:
                raise ValidationError(f"{definition.label} „{part}“ ist kein Auswahlwert.")
            ids.append(pk)
        return ids[0] if definition.type == FieldType.CHOICE else list(dict.fromkeys(ids))
    if definition.type == FieldType.DATE:
        parsed = parse_date(text)
        if parsed is None:
            raise ValidationError(f"{definition.label} „{text}“ ist kein gültiges Datum.")
        return field_values.clean_value(definition, parsed)
    return field_values.clean_value(definition, text)


def _parse_row(number: int, row: list[str], mapping: dict[int, str], lookup: _Lookup, errors: list[str]) -> PlannedRow:
    """Zelleninhalte prüfen; Fehler (Text) landen in ``errors``."""
    planned = PlannedRow(number=number, name="", person=None)
    for index, key in mapping.items():
        text = _cell(row, index)
        if not text:
            continue
        label = TARGETS.get(key, "")
        if key in ("birth_date", "club_joined_on"):
            parsed = parse_date(text)
            if parsed is None:
                errors.append(f"{label} „{text}“ ist kein gültiges Datum.")
            elif key == "birth_date":
                if parsed > lookup.today:
                    errors.append(f"{label} „{text}“ liegt in der Zukunft.")
                else:
                    planned.data[key] = parsed
            else:
                planned.club_joined_on = parsed
        elif key == "gender":
            gender = GENDER_WORDS.get(text.casefold())
            if gender is None:
                errors.append(f"{label} „{text}“ ist unbekannt (erlaubt: w, m, d, weiblich, männlich, divers).")
            else:
                planned.data[key] = str(gender)
        elif key == "email":
            try:
                validate_email(text)
                planned.data[key] = text
            except ValidationError:
                errors.append(f"{label} „{text}“ ist keine gültige E-Mail-Adresse.")
        elif key == "member_number":
            planned.member_number = text
        elif key == "departments":
            for part in (p.strip() for p in text.split(",") if p.strip()):
                department = lookup.departments.get(part.casefold())
                if department is None:
                    errors.append(f"Abteilung „{part}“ gibt es nicht.")
                elif department not in planned.departments:
                    planned.departments.append(department)
        elif key in PERSON_FIELDS:
            max_length = getattr(Person._meta.get_field(key), "max_length", None)
            if max_length and len(text) > max_length:
                errors.append(f"{label} ist zu lang (höchstens {max_length} Zeichen).")
            else:
                planned.data[key] = text
        elif key in lookup.definitions:
            definition = lookup.definitions[key]
            try:
                value = _field_value(definition, text)
            except ValidationError as exc:
                errors.extend(exc.messages)
            else:
                planned.field_values.setdefault(definition.department_id, {})[definition.key] = value
    planned.name = f"{planned.data.get('first_name', '')} {planned.data.get('last_name', '')}".strip()
    return planned


def _match_person(planned: PlannedRow, lookup: _Lookup, errors: list[str]) -> Person | None:
    by_number = lookup.by_number.get(planned.member_number) if planned.member_number else None
    first, last = planned.data.get("first_name", ""), planned.data.get("last_name", "")
    birth = planned.data.get("birth_date")
    found: list[Person] = []
    if first and last and birth:
        found = lookup.by_name.get((*_name_key(first, last), birth), [])
    if by_number is not None:
        if found and by_number not in found:
            errors.append(
                f"Mitgliedsnummer {planned.member_number} gehört zu {by_number}, "
                f"Name und Geburtsdatum passen zu {found[0]}."
            )
            return None
        return by_number
    if len(found) > 1:
        errors.append(f"Mehrere vorhandene Personen passen zu {first} {last}; bitte die Mitgliedsnummer angeben.")
    elif found:
        return found[0]
    elif first and last and not birth:
        # Ohne Geburtsdatum nur eindeutig: genau eine vorhandene Person mit diesem Namen, auch ohne Geburtsdatum
        without_birth = lookup.by_name_without_birth.get(_name_key(first, last), [])
        if len(without_birth) == 1:
            return without_birth[0]
    return None


def _describe_changes(planned: PlannedRow) -> list[str]:
    """Für die Vorschau: Änderungen an Name und Geburtsdatum einer vorhandenen Person."""
    person = planned.person
    if person is None:
        return []
    data = planned.data
    changes = []
    new_name = f"{data.get('first_name', person.first_name)} {data.get('last_name', person.last_name)}".strip()
    if new_name != person.display_name:
        changes.append(f"Name ändert sich: {person.display_name} → {new_name}")
    new_birth = data.get("birth_date")
    if new_birth is not None and person.birth_date is not None and new_birth != person.birth_date:
        changes.append(f"Geburtsdatum ändert sich: {person.birth_date:%d.%m.%Y} → {new_birth:%d.%m.%Y}")
    return changes


def _check_memberships(planned: PlannedRow, lookup: _Lookup, errors: list[str]) -> None:
    """Fachliche Vorabprüfung der Mitgliedschaften, damit das Übernehmen nicht scheitert."""
    person = planned.person
    joined = planned.club_joined_on or lookup.today
    membership = lookup.memberships.get(person.pk) if person else None
    active = lookup.active_departments.get(person.pk, set()) if person else set()
    if membership is not None and membership.left_on is not None and (planned.departments or planned.club_joined_on):
        errors.append(f"{person} ist am {membership.left_on:%d.%m.%Y} aus dem Verein ausgetreten.")
        return
    if membership is not None and planned.departments and joined < membership.joined_on:
        errors.append(
            f"Der Eintritt am {joined:%d.%m.%Y} liegt vor dem Vereinseintritt ({membership.joined_on:%d.%m.%Y})."
        )
    for pk in planned.field_values:
        if not any(d.pk == pk for d in planned.departments) and pk not in active:
            department = next((d for d in lookup.departments.values() if d.pk == pk), None)
            errors.append(
                f"Felder der Abteilung „{department}“ gibt es nur für Abteilungsmitglieder; "
                "die Abteilung fehlt in der Zeile."
            )


def _auto_department(planned: PlannedRow, mapping: dict[int, str], lookup: _Lookup) -> None:
    """Einspartenverein ohne Spalte „Abteilungen“: neue Personen, Zeilen mit Vereinsdaten (Mitgliedsnummer oder
    Eintritt) und Zeilen mit Feldwerten für Vereinsmitglieder kommen in die eine Abteilung. Eine vorhandene Person
    ohne Vereinsmitgliedschaft und ohne Vereinsdaten in der Zeile bleibt, was sie ist."""
    single = lookup.single
    if single is None or "departments" in mapping.values():
        return
    membership = lookup.memberships.get(planned.person.pk) if planned.person else None
    has_club_data = bool(planned.member_number or planned.club_joined_on)
    if planned.person is None or (membership is None and has_club_data):
        join = True
    else:
        join = membership is not None and single.pk in planned.field_values
    if join and single not in planned.departments:
        planned.departments.append(single)


def plan_import(headers: list[str], rows: list[list[str]], mapping: dict[int, str]) -> ImportPlan:
    """Prüft alle Zeilen, ohne etwas zu speichern. Die Datenbank wird nur einmal vorab gelesen."""
    plan = ImportPlan()
    lookup = _build_lookup(mapping, rows)
    seen: dict[tuple[Any, ...], PlannedRow] = {}
    for offset, row in enumerate(rows):
        number = offset + 2
        if not any(cell.strip() for cell in row):
            continue
        errors: list[str] = []
        planned = _parse_row(number, row, mapping, lookup, errors)
        planned.person = _match_person(planned, lookup, errors)
        if (
            planned.person is None
            and not errors
            and not (planned.data.get("first_name") and planned.data.get("last_name"))
        ):
            errors.append(
                "Vorname und Nachname fehlen; ohne bekannte Mitgliedsnummer kann keine Person angelegt werden."
            )
        if planned.person is not None:
            planned.name = str(planned.person)
            planned.changes = _describe_changes(planned)
        if not errors:
            _auto_department(planned, mapping, lookup)
            _check_memberships(planned, lookup, errors)
        keys: list[tuple[Any, ...]] = []
        if planned.person is not None:
            keys.append(("p", planned.person.pk))
        if planned.member_number:
            keys.append(("n", planned.member_number))
        if planned.data.get("birth_date") and planned.name:
            keys.append(("d", planned.name.casefold(), planned.data["birth_date"]))
        earlier = next((seen[key] for key in keys if key in seen), None)
        if earlier is not None and not errors and planned.person is None and ("n", planned.member_number) in seen:
            other = earlier.name.casefold()
            if planned.name and other and other != planned.name.casefold():
                errors.append(
                    f"Mitgliedsnummer {planned.member_number} gehört in Zeile {earlier.number} zu {earlier.name}."
                )
        if (
            earlier is not None
            and not errors
            and planned.member_number
            and earlier.member_number
            and planned.member_number != earlier.member_number
        ):
            errors.append(
                f"Zeile {earlier.number} hat dieselbe Person mit der Mitgliedsnummer {earlier.member_number}; "
                f"hier steht {planned.member_number}."
            )
        plan.errors.extend((number, message) for message in errors)
        if errors:
            continue
        if planned.person is None and earlier is None and not planned.data.get("birth_date"):
            plan.warnings.append((number, NO_BIRTH_DATE_WARNING))
        if earlier is not None:
            earlier.merge(planned)
            plan.notes.append(
                (
                    number,
                    f"Zeile {number} gehört zur selben Person wie Zeile {earlier.number} und wurde zusammengeführt.",
                )
            )
            for key in keys:
                seen.setdefault(key, earlier)
            continue
        (plan.updates if planned.person is not None else plan.creates).append(planned)
        for key in keys:
            seen[key] = planned
    return plan


def _apply_row(planned: PlannedRow, by: User | None) -> bool:
    """Eine Zeile übernehmen; ``True`` bei neu angelegter Person."""
    today = timezone.localdate()
    created = planned.person is None
    if planned.person is None:
        person = services.create_person(planned.data, by, how=HOW)
    else:
        person = planned.person
        changed = {k: v for k, v in planned.data.items() if getattr(person, k) != v}
        if changed:
            services.update_person(person, changed, by, fields=PERSON_FIELDS, how=HOW)
    joined = planned.club_joined_on or today
    membership = ClubMembership.objects.filter(person=person).first()
    if membership is None and (created or planned.departments or planned.club_joined_on or planned.member_number):
        services.join_club(person, joined, by, member_number=planned.member_number, how=HOW)
    elif membership is not None and planned.member_number and membership.member_number != planned.member_number:
        services.set_member_number(person, planned.member_number, by, how=HOW)
    active = {d.pk for d in services.person_departments(person)}
    for department in planned.departments:
        if department.pk not in active:
            services.join_department(person, department, joined, by, how=HOW)
    for department_pk, values in planned.field_values.items():
        profile, _ = DepartmentProfile.objects.get_or_create(person=person, department_id=department_pk)
        field_values.set_values(profile, values, by, how=HOW)
    return created


def apply_import(plan: ImportPlan, by: User | None) -> ImportResult:
    """Alle gültigen Zeilen in einer Transaktion übernehmen. Jeder Fehler bricht alles ab (nichts wird gespeichert)."""
    result = ImportResult()
    with transaction.atomic():
        for planned in (*plan.creates, *plan.updates):
            if _apply_row(planned, by):
                result.created += 1
            else:
                result.updated += 1
    return result
