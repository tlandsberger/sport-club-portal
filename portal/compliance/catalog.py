"""Vorlagen und Versionen anlegen, ändern und löschen. Rechte prüfen die Views (``rights``), die fachlichen Regeln
(Spec 5.1, 5.2) stehen hier. Das Protokoll nennt nie den Text einer Vorlage."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from copy import copy
from typing import Any

from django.db import transaction
from django.db.models import Max

from portal.club.models import Department
from portal.core import audit
from portal.core.audit import Area

from .models import MAX_REMINDER_DAYS, Audience, Cycle, Feature, Kind, Template, TemplateVersion

FIELDS = (
    "name",
    "is_active",
    "audience",
    "feature",
    "cycle",
    "validity_months",
    "allows_attachment",
    "four_eyes",
    "reminder_days",
)


class CatalogError(Exception):
    """Verstoß gegen eine Regel; der Text ist für die Oberfläche."""


# Antworten: Erklärungen und Nachweise melden sich hier an, damit beantwortete Versionen unverändert bleiben.

UsageCheck = Callable[[Sequence[TemplateVersion]], Iterable[int]]
_usage: list[UsageCheck] = []


def register_usage(func: UsageCheck) -> None:
    """Prüfung anmelden (in ``AppConfig.ready``): bekommt Versionen und liefert die Primärschlüssel derer mit
    Antworten, gebündelt in einer Abfrage. Doppeltes Anmelden zählt einmal."""
    if func not in _usage:
        _usage.append(func)


def snapshot_usage() -> list[UsageCheck]:
    return list(_usage)


def restore_usage(checks: list[UsageCheck]) -> None:
    _usage[:] = checks


def answered_ids(versions: Sequence[TemplateVersion]) -> set[int]:
    """Primärschlüssel der Versionen mit Antworten."""
    found: set[int] = set()
    for check in _usage:
        found.update(check(versions))
    return found


def has_answers(version: TemplateVersion) -> bool:
    return version.pk in answered_ids([version])


def template_in_use(template: Template) -> bool:
    """Gibt es auf irgendeine Version der Vorlage eine Antwort?"""
    return bool(answered_ids(list(template.versions.all())))


# Vorlagen


def _clean(template: Template) -> None:
    """Regeln prüfen und Felder, die es bei der Art nicht gibt, leeren."""
    template.name = str(template.name).strip()
    if not template.name:
        raise CatalogError("Gib der Vorlage einen Namen.")
    if template.kind not in Kind.values:
        raise CatalogError("Wähle eine Art.")
    if template.feature not in Feature.values:
        raise CatalogError("Unbekanntes Merkmal.")
    if template.kind == Kind.DECLARATION:
        if template.cycle not in Cycle.values:
            raise CatalogError("Wähle den Turnus der Erklärung.")
    else:
        template.cycle = ""
    _check_feature(template)
    if template.kind != Kind.PROOF:
        template.validity_months, template.allows_attachment, template.four_eyes = None, False, False
    elif template.validity_months == 0:
        raise CatalogError("Die Gültigkeit ist mindestens ein Monat oder bleibt leer (unbefristet).")
    if template.reminder_days is not None and template.reminder_days > MAX_REMINDER_DAYS:
        raise CatalogError(f"Der Erinnerungsvorlauf ist höchstens {MAX_REMINDER_DAYS} Tage.")
    _check_audience(template)


def _check_feature(template: Template) -> None:
    if template.feature == Feature.POLICE_CERTIFICATE:
        if template.kind != Kind.PROOF or template.department is not None:
            raise CatalogError("Das Führungszeugnis gibt es nur als Nachweis des Vereins.")
        if template.allows_attachment:
            raise CatalogError("Das Führungszeugnis wird ohne Anhang geführt.")
    if template.feature == Feature.TRAINER_ALLOWANCE and (
        template.kind != Kind.DECLARATION or template.cycle != Cycle.YEARLY
    ):
        raise CatalogError("Die Übungsleiterpauschale gibt es nur als Erklärung je Kalenderjahr.")
    if template.feature and template.is_active:
        others = Template.objects.filter(department=template.department, feature=template.feature, is_active=True)
        if others.exclude(pk=template.pk).exists():
            raise CatalogError(
                f"Es gibt schon eine aktive Vorlage mit dem Merkmal „{Feature(template.feature).label}“."
            )


def _check_audience(template: Template) -> None:
    chosen = [str(value) for value in template.audience or []]
    if not chosen or any(value not in Audience.values for value in chosen):
        raise CatalogError("Wähle eine Zielgruppe.")
    if template.kind != Kind.CONSENT and set(chosen) != {Audience.TRAINERS}:
        raise CatalogError("Erklärungen und Nachweise richten sich nur an Übungsleiter.")
    if Audience.CLUB_MEMBERS in chosen and template.department is not None:
        raise CatalogError("Vereinsmitglieder gibt es als Zielgruppe nur bei Vorlagen des Vereins.")
    template.audience = [value for value in Audience.values if value in chosen]


def check_change(template: Template, data: dict[str, Any]) -> None:
    """Regeln für eine Änderung prüfen, ohne zu speichern (technische Verwaltung)."""
    changed = copy(template)
    for name in FIELDS:
        if name in data:
            setattr(changed, name, data[name])
    _clean(changed)


def _snapshot(template: Template) -> dict[str, Any]:
    values = audit.snapshot(template, FIELDS)
    values["audience"] = [Audience(value).label for value in template.audience]
    return values


@transaction.atomic
def create_template(department: Department | None, data: dict[str, Any], by: Any) -> Template:
    template = Template(department=department, kind=data.get("kind", ""))
    for name in FIELDS:
        if name in data:
            setattr(template, name, data[name])
    _clean(template)
    template.save()
    audit.log(
        Area.COMPLIANCE,
        "template_create",
        f"Vorlage „{template}“ ({template.get_kind_display()}) angelegt",
        actor=by,
    )
    return template


@transaction.atomic
def update_template(template: Template, data: dict[str, Any], by: Any) -> None:
    """Felder aus ``data`` ändern. Art und Veranstalter stehen fest, Merkmal und Turnus ab der ersten Antwort."""
    stored = Template.objects.select_for_update().get(pk=template.pk)
    if data.get("kind", stored.kind) != stored.kind:
        raise CatalogError("Die Art einer Vorlage lässt sich nicht ändern.")
    before = _snapshot(stored)
    fixed = (stored.feature, stored.cycle)
    for name in FIELDS:
        if name in data:
            setattr(stored, name, data[name])
    _clean(stored)
    if (stored.feature, stored.cycle) != fixed and template_in_use(stored):
        raise CatalogError("Merkmal und Turnus stehen fest, weil auf die Vorlage schon geantwortet wurde.")
    changes = audit.diff(before, _snapshot(stored), audit.labels_for(Template, FIELDS))
    if changes:
        stored.save(update_fields=list(FIELDS))
        audit.log(Area.COMPLIANCE, "template_update", f"Vorlage „{stored}“ geändert", actor=by, changes=changes)
    for name in FIELDS:
        setattr(template, name, getattr(stored, name))


# Versionen


def current_version(template: Template) -> TemplateVersion | None:
    return template.versions.order_by("-number").first()


def current_versions(templates: Iterable[Template]) -> dict[int, TemplateVersion]:
    """Wie ``current_version`` je Vorlage, in einer Abfrage."""
    rows = TemplateVersion.objects.filter(template__in=templates).order_by("number")
    return {row.template_id: row for row in rows}


def content_since(templates: Iterable[Template]) -> dict[int, int]:
    """Je Vorlage die Nummer der jüngsten Version mit geändertem Inhalt (die erste zählt immer); Antworten auf
    ältere Versionen gelten nicht mehr. Eine Abfrage."""
    rows = (
        TemplateVersion.objects.filter(template__in=templates, content_changed=True)
        .order_by()
        .values_list("template_id")
        .annotate(Max("number"))
    )
    return dict(rows)


def _text(value: str) -> str:
    text = value.strip()
    if not text:
        raise CatalogError("Gib den Text der Version ein.")
    return text


@transaction.atomic
def add_version(template: Template, text: str, content_changed: bool, by: Any) -> TemplateVersion:
    """Neue Version mit der nächsten Nummer; die erste gilt immer als geänderter Inhalt."""
    text = _text(text)
    stored = Template.objects.select_for_update().get(pk=template.pk)
    first = not stored.versions.exists()
    if content_changed and not first and stored.kind == Kind.PROOF:
        raise CatalogError(
            "„Inhalt geändert“ gibt es nur bei Erklärungen und Einwilligungen; Nachweise bleiben gültig."
        )
    number = stored.last_version_number + 1
    version = TemplateVersion.objects.create(
        template=template,
        number=number,
        text=text,
        content_changed=content_changed or first,
        created_by=by if getattr(by, "is_authenticated", False) else None,
    )
    Template.objects.filter(pk=template.pk).update(last_version_number=number)
    template.last_version_number = number
    note = " (Inhalt geändert)" if content_changed else ""
    audit.log(Area.COMPLIANCE, "version_add", f"Vorlage „{template}“: Version {number} angelegt{note}", actor=by)
    return version


def _unanswered(version: TemplateVersion) -> None:
    if has_answers(version):
        raise CatalogError("Auf diese Version wurde schon geantwortet. Lege stattdessen eine neue Version an.")


@transaction.atomic
def edit_version(version: TemplateVersion, text: str, by: Any) -> None:
    _unanswered(version)
    text = _text(text)
    if text == version.text:
        return
    version.text = text
    version.save(update_fields=["text"])
    audit.log(
        Area.COMPLIANCE, "version_edit", f"Vorlage „{version.template}“: Version {version.number} geändert", actor=by
    )


@transaction.atomic
def delete_version(version: TemplateVersion, by: Any) -> None:
    """Unbeantwortete Version löschen. War mit ihr der Inhalt geändert, gilt das für die folgende Version weiter,
    sonst würden frühere Antworten wieder gültig."""
    _unanswered(version)
    template, number = version.template, version.number
    if version.content_changed:
        following = template.versions.filter(number__gt=number).order_by("number").first()
        if following is not None:
            TemplateVersion.objects.filter(pk=following.pk).update(content_changed=True)
    version.delete()
    audit.log(Area.COMPLIANCE, "version_delete", f"Vorlage „{template}“: Version {number} gelöscht", actor=by)
