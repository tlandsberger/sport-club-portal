"""Einwilligungen (Spec 5.4): erteilen, ablehnen bzw. widerrufen, auf Papier erfassen und ihr Stand.

Je Vorgang ein Eintrag (``ConsentRecord``), nie geändert. Stand ist der jüngste Eintrag auf der jüngsten Version mit
geändertem Inhalt oder einer späteren; ältere Einträge zählen dann nicht mehr (offen, „nicht eingewilligt“). Wer für
eine Person antwortet, regelt dieselbe Regel wie bei Erklärungen (``declarations.answerers``). Ja und Ablehnung nur,
solange sich die Vorlage an die Person richtet; eine geltende Einwilligung lässt sich immer widerrufen. Keine
Bestätigung per Mail; das Protokoll nennt nie den Text der Vorlage."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from portal.core import audit
from portal.core.audit import Area
from portal.people import rights as people_rights
from portal.people.models import Person

from . import catalog, declarations, rights, status
from .models import Channel, ConsentRecord, Kind, Template, TemplateVersion


class ConsentError(Exception):
    """Verstoß gegen eine Regel; der Text ist für die Oberfläche."""


def can_answer(user: Any, person: Person) -> bool:
    """Für die Person einwilligen oder widerrufen (wie ``declarations.can_answer``)."""
    return declarations.can_answer(user, person)


# Stand


def current(person_ids: Collection[int], templates: Sequence[Template]) -> dict[tuple[int, int], ConsentRecord | None]:
    """Je (Person, Vorlage) der jüngste gültige Eintrag, ``None`` = offen. Zwei Abfragen."""
    since = catalog.content_since(templates)
    found: dict[tuple[int, int], ConsentRecord | None] = {
        (person_id, template.pk): None for person_id in person_ids for template in templates
    }
    rows = ConsentRecord.objects.filter(version__template__in=templates, person_id__in=person_ids)
    for row in rows.select_related("version").order_by("recorded_at", "pk"):
        template_id = row.version.template_id
        if row.version.number >= since.get(template_id, 0):
            found[(row.person_id, template_id)] = row
    return found


def answers(
    templates: Sequence[Template], person_ids: Collection[int], today: date
) -> dict[tuple[int, int], status.Answer]:
    """Stände für ``status.register_answers``."""
    found = {}
    for (person_id, template_id), record in current(person_ids, templates).items():
        if record is not None:
            state = status.State.GRANTED if record.granted else status.State.DECLINED
            found[(template_id, person_id)] = status.Answer(state, None, record)
    return found


def answered_versions(versions: Sequence[TemplateVersion]) -> Iterable[int]:
    """Versionen mit Einträgen (``catalog.register_usage``)."""
    return ConsentRecord.objects.filter(version__in=versions).values_list("version_id", flat=True).distinct()


def entry_for(person: Person, template: Template, today: date | None = None) -> status.Entry | None:
    """Stand der Einwilligung, wenn sie sich an die Person richtet (aktive Vorlage mit Version)."""
    if template.kind != Kind.CONSENT:
        return None
    return next((e for e in status.for_person(person, today, [Kind.CONSENT]) if e.template.pk == template.pk), None)


def _stands(person: Person, template: Template) -> bool:
    """Gilt gerade eine Einwilligung? Dann ist der Widerruf immer möglich, auch wenn sie nicht mehr abgefragt wird
    (Vorlage oder Abteilung deaktiviert, Person nicht mehr in der Zielgruppe)."""
    if template.kind != Kind.CONSENT:
        return False
    record = current([person.pk], [template])[(person.pk, template.pk)]
    return record is not None and record.granted


def _asked(person: Person, template: Template, today: date) -> status.Entry:
    entry = entry_for(person, template, today)
    if entry is None:
        raise ConsentError("Diese Einwilligung betrifft die Person nicht.")
    return entry


# Verlauf und „Meine Daten“


@dataclass(frozen=True)
class HistoryRow:
    record: ConsentRecord
    label: str  # „eingewilligt“, „abgelehnt“ oder „widerrufen“


def history(person: Person, templates: Sequence[Template]) -> dict[int, list[HistoryRow]]:
    """Je Vorlage alle Einträge der Person, der neueste zuerst; zwei Abfragen. Ein Nein nach einem Ja, das bis
    dahin galt (kein geänderter Inhalt dazwischen), ist ein Widerruf, sonst eine Ablehnung."""
    changes: dict[int, list[int]] = {}
    for template_id, number in TemplateVersion.objects.filter(template__in=templates, content_changed=True).values_list(
        "template_id", "number"
    ):
        changes.setdefault(template_id, []).append(number)
    found: dict[int, list[HistoryRow]] = {}
    granted_in: dict[int, int] = {}  # Vorlage → Versionsnummer des letzten Ja
    rows = ConsentRecord.objects.filter(person=person, version__template__in=templates)
    for row in rows.select_related("version").order_by("recorded_at", "pk"):
        template_id, number = row.version.template_id, row.version.number
        if row.granted:
            label = "eingewilligt"
            granted_in[template_id] = number
        else:
            since = granted_in.pop(template_id, None)
            stood = since is not None and not any(since < n <= number for n in changes.get(template_id, []))
            label = "widerrufen" if stood else "abgelehnt"
        found.setdefault(template_id, []).insert(0, HistoryRow(row, label))
    return found


@dataclass(frozen=True)
class MyConsent:
    entry: status.Entry
    latest: HistoryRow | None  # Eintrag zum Stand; bei „offen“ der jüngste, nicht mehr gültige
    retired: bool = False  # erteilt, aber nicht mehr abgefragt: nur noch widerrufen

    @property
    def label(self) -> str:
        if self.entry.state == status.State.OPEN or self.latest is None:
            return "offen"
        return self.latest.label


def my_consents(person: Person, today: date | None = None) -> list[MyConsent]:
    """Alle Einwilligungen, die die Person betreffen, mit Stand, danach die geltenden, die nicht mehr abgefragt
    werden; feste Zahl Abfragen."""
    entries = status.for_person(person, today, [Kind.CONSENT])
    answered = Template.objects.filter(kind=Kind.CONSENT, versions__consent_records__person=person).distinct()
    others = list(
        answered.exclude(pk__in=[entry.template.pk for entry in entries]).select_related("department").order_by("name")
    )
    standing = current([person.pk], others) if others else {}
    retired = [
        status.Entry(template, person, status.State.GRANTED, None, record)
        for template in others
        if (record := standing[(person.pk, template.pk)]) is not None and record.granted
    ]
    if not entries and not retired:
        return []
    rows = history(person, [entry.template for entry in [*entries, *retired]])
    found = []
    for entry in [*entries, *retired]:
        given = rows.get(entry.template.pk, [])
        record_pk = entry.answer.pk if entry.answer else None
        latest = next((row for row in given if row.record.pk == record_pk), given[0] if given else None)
        found.append(MyConsent(entry, latest, entry in retired))
    return found


# Erteilen, ablehnen, widerrufen


@transaction.atomic
def answer(person: Person, template: Template, granted: bool, by: Any, *, read_version: int) -> ConsentRecord:
    """Im Portal einwilligen oder ablehnen bzw. widerrufen. ``read_version`` ist die angezeigte Nummer: Kam
    inzwischen eine neue dazu, zählt die Antwort nicht. Ohne Recht 404, wenn der Benutzer die Person nicht sieht,
    sonst 403."""
    if not can_answer(by, person):
        if not people_rights.can_view_person(by, person):
            raise Http404
        raise PermissionDenied
    stands = _stands(person, template)
    if granted or not stands:
        _asked(person, template, timezone.localdate())
    version = catalog.current_version(template)
    if version is None:  # pragma: no cover – gefragt wird nur, was eine Version hat
        raise ConsentError("Die Vorlage hat noch keine Version.")
    if read_version != version.number:
        raise ConsentError("Es gibt inzwischen eine neue Version. Lies sie und entscheide dann.")
    record = ConsentRecord.objects.create(
        person=person,
        version=version,
        granted=granted,
        recorded_at=timezone.now(),
        recorded_by=by,
        recorded_by_name=str(people_rights.person_of(by)),
        channel=Channel.PORTAL,
    )
    _log(record, stands, by)
    return record


@transaction.atomic
def record_paper(person: Person, template: Template, granted: bool, by: Any, given_on: date) -> ConsentRecord:
    """Auf Papier erteilte oder widerrufene Einwilligung nachtragen. Sie gilt für die Version, die am Tag der
    Unterschrift aktuell war (älter als das Portal: die erste); vor einem späteren geänderten Inhalt zählt sie
    nicht mehr. Zeitpunkt ist der Tag der Unterschrift, bei heute der Moment der Erfassung."""
    if not rights.can_record_consent(by, template, person):
        raise PermissionDenied
    today = timezone.localdate()
    if given_on > today:
        raise ConsentError("Das Datum liegt in der Zukunft.")
    stands = _stands(person, template)
    if granted or not stands:
        _asked(person, template, today)
    versions = list(template.versions.order_by("number"))
    version = next((v for v in reversed(versions) if timezone.localtime(v.created_at).date() <= given_on), versions[0])
    moment = timezone.now() if given_on == today else timezone.make_aware(datetime.combine(given_on, time(12)))
    record = ConsentRecord.objects.create(
        person=person,
        version=version,
        granted=granted,
        recorded_at=moment,
        recorded_by=by,
        recorded_by_name=str(people_rights.person_of(by) or by),
        channel=Channel.PAPER,
    )
    _log(record, stands, by)
    return record


def _log(record: ConsentRecord, stood: bool, by: Any) -> None:
    """Ein Nein nach gültigem Ja ist ein Widerruf, sonst eine Ablehnung."""
    if record.granted:
        action, verb = "consent_grant", "erteilt"
    else:
        action = "consent_decline"
        verb = "widerrufen" if stood else "abgelehnt"
    version = record.version
    paper = f" (auf Papier erfasst, unterschrieben am {timezone.localtime(record.recorded_at):%d.%m.%Y})"
    audit.log(
        Area.COMPLIANCE,
        action,
        f"{record.person}: Einwilligung „{version.template}“ (Version {version.number}) {verb}"
        + (paper if record.channel == Channel.PAPER else ""),
        actor=by,
        person_id=record.person_id,
    )
