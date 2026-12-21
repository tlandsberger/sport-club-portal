"""Eigene Felder je Abteilung: Werte prüfen, speichern, anzeigen und als Formular bereitstellen."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area

from .models import DepartmentProfile, FieldDefinition, FieldOption, FieldType

if TYPE_CHECKING:
    from portal.accounts.models import User

DELETED = "(gelöschter Wert)"
# Zahlen nur als Ziffern mit höchstens einem Dezimaltrenner, ohne Exponent („1e5“)
_PLAIN_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
# Formularwert für einen gespeicherten, inzwischen gelöschten Auswahlwert: bleibt er gewählt, bleibt der gespeicherte
# Wert unverändert.
KEEP_DELETED = "deleted"


def _is_empty(raw: Any) -> bool:
    return raw is None or raw == "" or raw == [] or (isinstance(raw, str) and not raw.strip())


def _option_id(field: FieldDefinition, raw: Any) -> int:
    try:
        if isinstance(raw, bool):
            raise ValueError
        pk = int(raw)
    except TypeError, ValueError:
        raise ValidationError(f"{field.label}: ungültige Auswahl.") from None
    if not field.options.filter(pk=pk).exists():
        raise ValidationError(f"{field.label}: Dieser Wert gehört nicht zum Feld.")
    return pk


def clean_value(field: FieldDefinition, raw: Any) -> Any:
    """Prüft einen Eingabewert und liefert die gespeicherte Form; ``None`` bei leerem Wert."""
    if _is_empty(raw):
        if field.required:
            raise ValidationError(f"{field.label} ist ein Pflichtfeld.")
        return None
    kind = field.type
    if kind == FieldType.TEXT:
        return str(raw).strip()
    if kind == FieldType.NUMBER:
        text = str(raw).strip().replace(",", ".")
        if not isinstance(raw, Decimal) and not _PLAIN_NUMBER.fullmatch(text):
            raise ValidationError(f"{field.label}: Bitte eine Zahl eingeben.")
        try:
            number = raw if isinstance(raw, Decimal) else Decimal(text)
        except InvalidOperation:
            raise ValidationError(f"{field.label}: Bitte eine Zahl eingeben.") from None
        if not number.is_finite():
            raise ValidationError(f"{field.label}: Bitte eine Zahl eingeben.")
        return format(number, "f")
    if kind == FieldType.DATE:
        if isinstance(raw, date):
            return raw.isoformat()
        try:
            return date.fromisoformat(str(raw).strip()).isoformat()
        except ValueError:
            raise ValidationError(f"{field.label}: Bitte ein gültiges Datum eingeben.") from None
    if kind == FieldType.BOOLEAN:
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in {"true", "on", "1", "ja"}:
            return True
        if text in {"false", "off", "0", "nein"}:
            return False
        raise ValidationError(f"{field.label}: Bitte Ja oder Nein wählen.")
    if kind == FieldType.CHOICE:
        return _option_id(field, raw)
    if kind == FieldType.MULTI_CHOICE:
        items = raw if isinstance(raw, list | tuple | set) else [raw]
        ids = [_option_id(field, item) for item in items]
        return list(dict.fromkeys(ids))
    raise ValidationError(f"{field.label}: unbekannte Feldart.")


def _german_number(text: str) -> str:
    return text.replace(".", ",")


def _display(field: FieldDefinition, value: Any, options: dict[int, str]) -> str:
    kind = field.type
    if kind == FieldType.NUMBER:
        text = _german_number(str(value))
        return f"{text} {field.unit}" if field.unit else text
    if kind == FieldType.DATE:
        try:
            return date.fromisoformat(str(value)).strftime("%d.%m.%Y")
        except ValueError:
            return str(value)
    if kind == FieldType.BOOLEAN:
        # Nach einem Wechsel der Feldart kann ein anderer Wert gespeichert sein: nur echte Ja-Werte zeigen „Ja“
        return "Ja" if value is True or value in ("true", "1") else "Nein"
    if kind == FieldType.CHOICE:
        return options.get(value, DELETED) if isinstance(value, int) else DELETED
    if kind == FieldType.MULTI_CHOICE:
        ids = value if isinstance(value, list) else []
        return ", ".join(options.get(pk, DELETED) for pk in ids)
    return str(value)


def display_value(field: FieldDefinition, value: Any) -> str:
    """Anzeigewert eines gespeicherten Werts (z. B. einer Angabe bei der Anmeldung); Auswahlwerte vorab laden
    (``prefetch_related("options")``)."""
    return _display(field, value, {option.pk: option.label for option in field.options.all()})


def _displayed(profile: DepartmentProfile) -> list[tuple[FieldDefinition, str]]:
    """Feld und Anzeigewert aller aktiven Felder mit Wert, in Feldreihenfolge."""
    result: list[tuple[FieldDefinition, str]] = []
    fields = profile.department.fields.filter(is_active=True).prefetch_related("options")
    for field in fields:
        value = profile.values.get(field.key)
        if value is None:
            continue
        options = {option.pk: option.label for option in field.options.all()}
        result.append((field, _display(field, value, options)))
    return result


def display_values(profile: DepartmentProfile) -> list[tuple[str, str]]:
    """Bezeichnung und Anzeigewert aller aktiven Felder mit Wert, in Feldreihenfolge."""
    return [(field.label, text) for field, text in _displayed(profile)]


def _audit_labels(department: Department) -> dict[str, str]:
    """Bezeichnung je Feldschlüssel für das Protokoll; gleiche Bezeichnungen bekommen den Schlüssel dazu."""
    fields = list(department.fields.all())
    counts: dict[str, int] = {}
    for field in fields:
        counts[field.label] = counts.get(field.label, 0) + 1
    return {f.key: f.label if counts[f.label] == 1 else f"{f.label} ({f.key})" for f in fields}


def set_values(
    profile: DepartmentProfile, values: dict[str, Any], by: User | None, *, self_service: bool = False, how: str = ""
) -> None:
    """Werte prüfen und speichern. Bei ``self_service`` zählen nur selbst änderbare Felder und Pflichtfelder werden
    nicht erzwungen. Fehler als ``ValidationError``; dann wird nichts gespeichert."""
    fields = {f.key: f for f in profile.department.fields.filter(is_active=True)}
    new_values = dict(profile.values)
    errors: list[str] = []
    for key, raw in values.items():
        field = fields.get(key)
        if field is None or (self_service and not field.self_editable):
            continue
        if field.type == FieldType.CHOICE and raw == KEEP_DELETED:
            continue
        kept: list[int] = []
        if field.type == FieldType.MULTI_CHOICE and isinstance(raw, list | tuple | set) and KEEP_DELETED in raw:
            raw = [item for item in raw if item != KEEP_DELETED]
            stored = profile.values.get(key)
            if not isinstance(stored, list):
                if not raw:
                    continue  # Wert aus einer früheren Feldart: unverändert lassen
                errors.append(
                    f"{field.label}: Der bisherige Wert passt nicht mehr zum Feldtyp. Entferne „{DELETED}“, um neue "
                    "Werte zu wählen."
                )
                continue
            kept = _deleted_ids(field, stored)
            if not raw and kept:
                # Nur gelöschte Werte bleiben gewählt: unverändert, auch bei einem Pflichtfeld
                new_values[key] = kept
                continue
        try:
            cleaned = None if _is_empty(raw) and self_service else clean_value(field, raw)
        except ValidationError as exc:
            errors.extend(exc.messages)
            continue
        if kept:
            cleaned = [*(cleaned or []), *kept]
        if cleaned is None:
            new_values.pop(key, None)
        else:
            new_values[key] = cleaned
    if errors:
        raise ValidationError(errors)
    with transaction.atomic():
        # Nach Schlüssel vergleichen, mit Bezeichnung anzeigen: Felder mit gleicher Bezeichnung überschreiben sich nicht
        before = {field.key: text for field, text in _displayed(profile)}
        profile.values = new_values
        profile.save()
        after = {field.key: text for field, text in _displayed(profile)}
        labels = _audit_labels(profile.department)
        changes = audit.diff(before, after, labels)
        for key in before.keys() - after.keys():
            changes[labels.get(key, key)] = [before[key], None]
        if changes:
            audit.log(
                Area.PEOPLE,
                "profile_update",
                f"Eigene Felder von {profile.person} in {profile.department} geändert" + (f" ({how})" if how else ""),
                actor=by,
                person_id=profile.person_id,
                changes=changes,
            )


class GermanDecimalField(forms.DecimalField):
    """Zahlenfeld, das Komma und Punkt als Dezimaltrenner annimmt, aber keinen Exponenten („1e5“)."""

    def to_python(self, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
            if value and not _PLAIN_NUMBER.fullmatch(value):
                raise ValidationError(self.error_messages["invalid"], code="invalid")
        return super().to_python(value)


def _option_ids(field: FieldDefinition) -> set[int]:
    return {option.pk for option in field.options.all()}


def _has_deleted_choice(field: FieldDefinition, value: Any) -> bool:
    """Hält ein Auswahlfeld einen Wert, den es nicht mehr gibt?"""
    if value is None:
        return False
    if field.type == FieldType.CHOICE:
        return value not in _option_ids(field)
    if field.type == FieldType.MULTI_CHOICE:
        return bool(_deleted_ids(field, value)) or not isinstance(value, list)
    return False


def _deleted_ids(field: FieldDefinition, value: Any) -> list[int]:
    ids = _option_ids(field)
    return [pk for pk in (value if isinstance(value, list) else []) if pk not in ids]


def _form_field(field: FieldDefinition, required: bool, *, deleted: bool = False) -> forms.Field:
    """Formularfeld; mit ``deleted`` bietet ein Auswahlfeld zusätzlich „(gelöschter Wert)“ an, damit der gespeicherte
    Wert beim Speichern erhalten bleibt, solange niemand das Feld ändert."""
    label = f"{field.label} ({field.unit})" if field.unit else field.label
    common: dict[str, Any] = {"label": label, "required": required}
    kind = field.type
    if kind == FieldType.NUMBER:
        return GermanDecimalField(widget=forms.TextInput(attrs={"inputmode": "decimal"}), **common)
    if kind == FieldType.DATE:
        return forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), **common)
    if kind == FieldType.BOOLEAN:
        return forms.BooleanField(**{**common, "required": False})
    choices: list[tuple[int | str, str]] = [(o.pk, o.label) for o in field.options.all()]
    if deleted:
        choices.append((KEEP_DELETED, DELETED))
    if kind == FieldType.CHOICE:
        return forms.ChoiceField(choices=[("", "---------"), *choices], **common)
    if kind == FieldType.MULTI_CHOICE:
        return forms.MultipleChoiceField(choices=choices, widget=forms.CheckboxSelectMultiple, **common)
    return forms.CharField(**common)


def form_field(field: FieldDefinition, required: bool) -> forms.Field:
    """Formularfeld für ein einzelnes Feld (z. B. als Angabe bei der Anmeldung)."""
    return _form_field(field, required)


def form_for(
    department: Department, *, self_service: bool, profile: DepartmentProfile | None = None
) -> type[forms.Form]:
    """Dynamisches Formular der aktiven Felder; bei ``self_service`` nur die selbst änderbaren, ohne Pflicht. Mit
    ``profile`` bieten Auswahlfelder mit gelöschtem gespeicherten Wert zusätzlich „(gelöschter Wert)“ an."""
    fields = department.fields.filter(is_active=True).prefetch_related("options")
    values = profile.values if profile is not None else {}
    attrs: dict[str, forms.Field] = {}
    for field in fields:
        if self_service and not field.self_editable:
            continue
        deleted = _has_deleted_choice(field, values.get(field.key))
        attrs[field.key] = _form_field(field, field.required and not self_service, deleted=deleted)
    return type("DepartmentProfileForm", (forms.Form,), attrs)


def initial_values(profile: DepartmentProfile) -> dict[str, Any]:
    """Gespeicherte Werte als Startwerte für ``form_for(..., profile=profile)``; Auswahlwerte als Text, gelöschte
    Auswahlwerte als „(gelöschter Wert)“ (``KEEP_DELETED``)."""
    initial: dict[str, Any] = {}
    for field in profile.department.fields.filter(is_active=True).prefetch_related("options"):
        value = profile.values.get(field.key)
        if value is None:
            continue
        option_ids = _option_ids(field)
        if field.type == FieldType.CHOICE:
            initial[field.key] = str(value) if value in option_ids else KEEP_DELETED
        elif field.type == FieldType.MULTI_CHOICE:
            selected = [str(pk) for pk in (value if isinstance(value, list) else []) if pk in option_ids]
            initial[field.key] = selected + ([KEEP_DELETED] if _has_deleted_choice(field, value) else [])
        elif field.type == FieldType.NUMBER:
            initial[field.key] = _german_number(str(value))
        else:
            initial[field.key] = value
    return initial


# Felder einer Abteilung festlegen (Abteilungsadministratoren). Protokolliert im Bereich „Verein und Abteilungen“.

DEFINITION_FIELDS = ("label", "type", "unit", "required", "self_editable", "is_active")


def _log_definition(action: str, text: str, by: User | None, changes: dict[str, Any] | None = None) -> None:
    audit.log(Area.CLUB, action, text, actor=by, changes=changes)


def create_field(department: Department, data: dict[str, Any], by: User | None) -> FieldDefinition:
    """Neues Feld am Ende der Liste der Abteilung."""
    top = department.fields.aggregate(top=Max("position"))["top"] or 0
    with transaction.atomic():
        field = FieldDefinition.objects.create(
            department=department, position=top + 1, **{k: v for k, v in data.items() if k in DEFINITION_FIELDS}
        )
        changes = audit.diff(
            {}, audit.snapshot(field, DEFINITION_FIELDS), audit.labels_for(FieldDefinition, DEFINITION_FIELDS)
        )
        _log_definition("field_create", f"Feld „{field.label}“ in {department} angelegt", by, changes)
    return field


def update_field(field: FieldDefinition, data: dict[str, Any], by: User | None) -> FieldDefinition:
    """Feld ändern. Gespeicherte Werte bleiben; was nicht mehr passt, zeigt die Anzeige als „(gelöschter Wert)“."""
    names = [name for name in DEFINITION_FIELDS if name in data]
    with transaction.atomic():
        before = audit.snapshot(field, names)
        for name in names:
            setattr(field, name, data[name])
        field.save()
        changes = audit.diff(before, audit.snapshot(field, names), audit.labels_for(FieldDefinition, names))
        if changes:
            _log_definition("field_update", f"Feld „{field.label}“ in {field.department} geändert", by, changes)
    return field


def set_field_active(field: FieldDefinition, active: bool, by: User | None) -> None:
    update_field(field, {"is_active": active}, by)


def add_option(field: FieldDefinition, label: str, by: User | None) -> FieldOption:
    label = label.strip()
    if not label:
        raise ValidationError("Bitte eine Bezeichnung eingeben.")
    top = field.options.aggregate(top=Max("position"))["top"] or 0
    with transaction.atomic():
        option = FieldOption.objects.create(field=field, label=label, position=top + 1)
        _log_definition("option_create", f"Auswahlwert „{label}“ für {field} angelegt", by)
    return option


def rename_option(option: FieldOption, label: str, by: User | None) -> None:
    label = label.strip()
    if not label:
        raise ValidationError("Bitte eine Bezeichnung eingeben.")
    old = option.label
    if old == label:
        return
    with transaction.atomic():
        option.label = label
        option.save()
        _log_definition("option_update", f"Auswahlwert von {option.field} umbenannt", by, {"Bezeichnung": [old, label]})


def delete_option(option: FieldOption, by: User | None) -> None:
    """Auswahlwert löschen, auch wenn Personen ihn haben: Diese Werte zeigen dann „(gelöschter Wert)“."""
    field, label = option.field, option.label
    with transaction.atomic():
        option.delete()
        _log_definition("option_delete", f"Auswahlwert „{label}“ von {field} gelöscht", by)
