"""Einwilligungen (Spec 5.4): erteilen, ablehnen bzw. widerrufen, auf Papier erfassen und ihr Stand.

Je Vorgang ein Eintrag (``ConsentRecord``); Antwort, Version und Zeitpunkt werden nie geändert, nur die Einordnung als
Widerruf (``withdrawal``) wird bei nachgetragenem Papier neu berechnet. Stand ist der jüngste Eintrag auf der jüngsten
Version mit geändertem Inhalt oder einer späteren; ältere Einträge zählen dann nicht mehr (offen, „nicht eingewilligt“).
Wer für eine Person antwortet, regelt dieselbe Regel wie bei Erklärungen (``declarations.answerers``). Ja und Ablehnung
nur, solange sich die Vorlage an die Person richtet; eine geltende Einwilligung lässt sich immer widerrufen, auch von
einer inzwischen veralteten Seite aus. Im Portal und auf der Gast-Seite entsteht kein weiterer Eintrag, wenn der
gewünschte Stand schon erreicht ist, auf Papier nur dann nicht, wenn derselbe Zettel schon erfasst ist. Keine
Bestätigung per Mail; das Protokoll nennt nie den Text der Vorlage. Gäste (ohne Benutzer) antworten auf ihrer Gast-Seite
(``guest_consents``, ``answer_as_guest``): nur Vorlagen mit der Zielgruppe Gäste, volljährig per Klick, minderjährig
oder ohne Geburtsdatum nur mit dem Namen der erziehungsberechtigten Person.
"""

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
from portal.events import guests
from portal.events.models import GuestProfile
from portal.people import rights as people_rights
from portal.people import services as people
from portal.people.models import Person

from . import audience, catalog, declarations, rights, status
from .models import Audience, Channel, ConsentRecord, Kind, Template, TemplateVersion

GUARDIAN_MAX = 200
GUARDIAN_SUFFIX = " (erziehungsberechtigt)"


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


def standing_grants(templates: Sequence[Template]) -> dict[tuple[int, int], ConsentRecord]:
    """Alle geltenden Einwilligungen zu den Vorlagen als (Vorlage, Person) → Eintrag, auch von Personen, die nicht
    mehr gefragt werden. Drei Abfragen."""
    persons = ConsentRecord.objects.filter(version__template__in=templates).values_list("person_id", flat=True)
    person_ids = set(persons.order_by().distinct())
    if not person_ids:
        return {}
    return {
        (template_id, person_id): record
        for (person_id, template_id), record in current(person_ids, templates).items()
        if record is not None and record.granted
    }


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
    """Je Vorlage alle Einträge der Person, der neueste zuerst; eine Abfrage."""
    return {template_id: rows for (_, template_id), rows in histories([person.pk], templates).items()}


def histories(person_ids: Collection[int], templates: Sequence[Template]) -> dict[tuple[int, int], list[HistoryRow]]:
    """Je (Person, Vorlage) alle Einträge, der neueste zuerst; eine Abfrage. Ob ein Nein ein Widerruf oder eine
    Ablehnung ist, steht am Eintrag (``_classify``)."""
    found: dict[tuple[int, int], list[HistoryRow]] = {}
    rows = ConsentRecord.objects.filter(person_id__in=person_ids, version__template__in=templates)
    for row in rows.select_related("version").order_by("recorded_at", "pk"):
        no = "widerrufen" if row.withdrawal else "abgelehnt"
        label = "eingewilligt" if row.granted else no
        found.setdefault((row.person_id, row.version.template_id), []).insert(0, HistoryRow(row, label))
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


def _stored(latest: ConsentRecord | None, granted: bool, version: TemplateVersion) -> ConsentRecord | None:
    """Der geltende Eintrag, wenn er zur Version schon dasselbe Ja oder Nein sagt (doppelt abgeschickt), markiert mit
    ``unchanged``; sonst ``None``."""
    if latest is None or latest.granted != granted or latest.version_id != version.pk:
        return None
    latest.unchanged = True
    return latest


def _classify(record: ConsentRecord) -> None:
    """``withdrawal`` für den neuen Eintrag und den direkt folgenden setzen (nachgetragenes Papier schiebt sich
    dazwischen): Widerruf ist ein Nein, dem unmittelbar ein Ja vorausgeht, das bis dahin galt. Betrachtet werden nur
    Einträge mit demselben Textstand, also ohne geänderten Inhalt dazwischen."""
    template = record.version.template
    changes = list(template.versions.filter(content_changed=True).values_list("number", flat=True))

    def text_state(row: ConsentRecord) -> int:
        return sum(number <= row.version.number for number in changes)

    rows = ConsentRecord.objects.filter(person_id=record.person_id, version__template=template)
    ordered = rows.select_related("version").order_by("recorded_at", "pk")
    same = [row for row in ordered if text_state(row) == text_state(record)]
    index = next(i for i, row in enumerate(same) if row.pk == record.pk)
    before = same[index - 1] if index else None
    record.withdrawal = not record.granted and before is not None and before.granted
    ConsentRecord.objects.filter(pk=record.pk).update(withdrawal=record.withdrawal)
    for after in same[index + 1 : index + 2]:
        ConsentRecord.objects.filter(pk=after.pk).update(withdrawal=not after.granted and record.granted)


@transaction.atomic
def answer(person: Person, template: Template, granted: bool, by: Any, *, read_version: int) -> ConsentRecord:
    """Im Portal einwilligen oder ablehnen bzw. widerrufen. ``read_version`` ist die angezeigte Nummer: Kam
    inzwischen eine neue dazu, zählt ein Ja nicht; ein Nein immer. Sagt der Stand schon dasselbe, kommt der
    bisherige Eintrag zurück (``unchanged``). Ohne Recht 404, wenn der Benutzer die Person nicht sieht, sonst 403."""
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
    if granted and read_version != version.number:
        raise ConsentError("Es gibt inzwischen eine neue Version. Lies sie und entscheide dann.")
    latest = current([person.pk], [template])[(person.pk, template.pk)]
    if stored := _stored(latest, granted, version):
        return stored
    record = ConsentRecord.objects.create(
        person=person,
        version=version,
        granted=granted,
        recorded_at=timezone.now(),
        recorded_by=by,
        recorded_by_name=str(people_rights.person_of(by)),
        channel=Channel.PORTAL,
    )
    _classify(record)
    _log(record, by)
    return record


@transaction.atomic
def record_paper(person: Person, template: Template, granted: bool, by: Any, given_on: date) -> ConsentRecord:
    """Auf Papier erteilte oder widerrufene Einwilligung nachtragen. Sie gilt für die Version, die am Tag der
    Unterschrift aktuell war (älter als das Portal: die erste); vor einem späteren geänderten Inhalt zählt sie
    nicht mehr. Zeitpunkt ist der Tag der Unterschrift, bei heute der Moment der Erfassung. Ist derselbe Zettel
    schon erfasst (Person, Version, Ja oder Nein, Tag der Unterschrift), kommt dieser Eintrag zurück (``unchanged``).
    Am Stand allein lässt sich das nicht erkennen: Eine jüngere Unterschrift muss erhalten bleiben, auch wenn ein
    älterer Zettel erst danach nachgetragen wird. Wird der Eintrag nicht der Stand, steht der Grund in
    ``standing_note`` (nicht gespeichert)."""
    if not rights.can_record_consent(by, template, person):
        raise PermissionDenied
    today = timezone.localdate()
    if given_on > today:
        raise ConsentError("Das Datum liegt in der Zukunft.")
    if granted or not _stands(person, template):
        _asked(person, template, today)
    versions = list(template.versions.order_by("number"))
    version = next((v for v in reversed(versions) if timezone.localtime(v.created_at).date() <= given_on), versions[0])
    slips = ConsentRecord.objects.filter(person=person, version=version, granted=granted, channel=Channel.PAPER)
    if stored := slips.select_related("version").filter(recorded_at__date=given_on).first():
        stored.unchanged = True
        return stored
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
    _classify(record)
    record.standing_note = _standing_note(record)
    _log(record, by, record.standing_note)
    return record


@transaction.atomic
def record_application(
    person: Person,
    template: Template,
    version: TemplateVersion,
    granted: bool,
    by: Any,
    given_on: date,
    *,
    given_by: Any = None,
    guardian_name: str = "",
) -> ConsentRecord:
    """Im Mitgliedsantrag erteilte oder abgelehnte Einwilligung eintragen, wenn die Vereinsleitung den Antrag annimmt
    (nur Vereinsleiter, sonst ``PermissionDenied``). Sie gilt für die im Antrag beantwortete ``version`` (vor einem
    späteren geänderten Inhalt zählt sie nicht mehr) und den Tag des Antrags ``given_on`` (heute: der Moment des
    Eintragens). Weg „im Mitgliedsantrag“: ``given_by`` ist der Benutzer, der den Antrag gestellt hat (öffentliches
    Formular: keiner), bei Minderjährigen ``guardian_name`` die erziehungsberechtigte Person. Derselbe Eintrag schon
    vorhanden (Person, Version, Ja oder Nein, Tag): dieser kommt zurück (``unchanged``)."""
    if not people_rights.is_club_head(by):
        raise PermissionDenied
    if version.template_id != template.pk:
        raise ValueError("Die Version gehört nicht zur Vorlage.")
    today = timezone.localdate()
    if given_on > today:
        raise ConsentError("Das Datum liegt in der Zukunft.")
    same = ConsentRecord.objects.filter(person=person, version=version, granted=granted, channel=Channel.APPLICATION)
    if stored := same.select_related("version").filter(recorded_at__date=given_on).first():
        stored.unchanged = True
        return stored
    guardian = (guardian_name or "").strip()[:GUARDIAN_MAX]
    signed = guardian[: GUARDIAN_MAX - len(GUARDIAN_SUFFIX)] + GUARDIAN_SUFFIX if guardian else str(person)
    moment = timezone.now() if given_on == today else timezone.make_aware(datetime.combine(given_on, time(12)))
    record = ConsentRecord.objects.create(
        person=person,
        version=version,
        granted=granted,
        recorded_at=moment,
        recorded_by=given_by,
        recorded_by_name=signed[:GUARDIAN_MAX],
        channel=Channel.APPLICATION,
        guardian_name=guardian,
    )
    _classify(record)
    _log(record, by)
    return record


def _standing_note(record: ConsentRecord) -> str:
    """Zusatz für Protokoll und Meldung, wenn ein nachgetragener Eintrag nicht der Stand ist, sonst leer."""
    template = record.version.template
    latest = current([record.person_id], [template])[(record.person_id, template.pk)]
    if latest is not None and latest.pk == record.pk:
        return ""
    if record.version.number < catalog.content_since([template]).get(template.pk, 0):
        return " (gilt nicht als Stand, der Text hat sich seither geändert)"
    return " (gilt nicht als Stand, es gibt einen jüngeren Eintrag)"


# Gast-Seite


def guest_consents(person: Person, today: date | None = None) -> list[MyConsent]:
    """Einwilligungen für die Gast-Seite: Vorlagen mit Zielgruppe Gäste, die sich über die Rolle Gast an die Person
    richten (Veranstalter ihrer Rollen Gast, beim Verein jeder), dazu geltende Einwilligungen solcher Vorlagen, die
    nicht mehr über die Rolle Gast abgefragt werden – die lassen sich nur noch widerrufen, denn ein Widerruf muss so
    einfach sein wie die Erteilung."""
    today = today or timezone.localdate()
    items = my_consents(person, today)
    if not items:
        return []
    groups = audience.groups([Audience.GUESTS], today, [person.pk])
    found = []
    for item in items:
        template = item.entry.template
        if Audience.GUESTS not in template.audience:
            continue
        if groups.includes(template, person.pk):
            found.append(item)
        elif item.entry.state == status.State.GRANTED:
            found.append(MyConsent(item.entry, item.latest, retired=True))
    return found


def needs_guardian(person: Person) -> bool:
    """Braucht die Antwort auf der Gast-Seite den Namen der erziehungsberechtigten Person (minderjährig oder ohne
    Geburtsdatum)?"""
    return not people.is_adult(person)


def _guardian(person: Person, given: str) -> str:
    if not needs_guardian(person):
        return ""
    name = (given or "").strip()
    if not name:
        raise ConsentError("Gib den Namen der erziehungsberechtigten Person an.")
    if len(name) > GUARDIAN_MAX:
        raise ConsentError(f"Der Name der erziehungsberechtigten Person darf höchstens {GUARDIAN_MAX} Zeichen haben.")
    return name


@transaction.atomic
def answer_as_guest(
    profile: GuestProfile, template: Template, granted: bool, guardian_name: str, *, read_version: int
) -> ConsentRecord:
    """Auf der Gast-Seite einwilligen oder ablehnen bzw. widerrufen (Weg „Gast-Seite“, ohne Benutzer). Nur solange
    die Gast-Seite gilt und die Vorlage den Gast betrifft (``guest_consents``). Ist der gewünschte Stand schon
    erreicht (doppelt abgeschickt), bleibt es beim bisherigen Eintrag. Der Name der erziehungsberechtigten Person
    steht am Eintrag, nicht im Protokoll. Die Version muss nur bei einem Ja die aktuelle sein."""
    person = profile.person
    item = None
    if guests.page_open(profile):
        item = next((found for found in guest_consents(person) if found.entry.template.pk == template.pk), None)
    if item is None:
        raise ConsentError("Diese Einwilligung betrifft dich nicht.")
    if granted and item.retired:
        raise ConsentError("Diese Einwilligung wird nicht mehr abgefragt.")
    guardian = _guardian(person, guardian_name)
    version = catalog.current_version(template)
    if version is None:  # pragma: no cover – gefragt wird nur, was eine Version hat
        raise ConsentError("Die Vorlage hat noch keine Version.")
    if granted and read_version != version.number:
        raise ConsentError("Es gibt inzwischen eine neue Version. Lies sie und entscheide dann.")
    latest = current([person.pk], [template])[(person.pk, template.pk)]
    if stored := _stored(latest, granted, version):
        return stored
    # Passt ins Feld: bei langen Namen bleibt der Zusatz, der Name wird gekürzt (voll in ``guardian_name``).
    signed = guardian[: GUARDIAN_MAX - len(GUARDIAN_SUFFIX)] + GUARDIAN_SUFFIX if guardian else str(person)
    record = ConsentRecord.objects.create(
        person=person,
        version=version,
        granted=granted,
        recorded_at=timezone.now(),
        recorded_by=None,
        recorded_by_name=signed[:GUARDIAN_MAX],
        channel=Channel.GUEST_PAGE,
        guardian_name=guardian,
    )
    _classify(record)
    _log(record, None)
    return record


def _log(record: ConsentRecord, by: Any, note: str = "") -> None:
    """Widerruf oder Ablehnung wie im Verlauf: nach ``withdrawal`` des Eintrags (``_classify``)."""
    if record.granted:
        action, verb = "consent_grant", "erteilt"
    else:
        action = "consent_decline"
        verb = "widerrufen" if record.withdrawal else "abgelehnt"
    version = record.version
    paper = f" (auf Papier erfasst, unterschrieben am {timezone.localtime(record.recorded_at):%d.%m.%Y})"
    audit.log(
        Area.COMPLIANCE,
        action,
        f"{record.person}: Einwilligung „{version.template}“ (Version {version.number}) {verb}"
        + (paper if record.channel == Channel.PAPER else "")
        + (" (auf der Gast-Seite)" if record.channel == Channel.GUEST_PAGE else "")
        + (" (im Mitgliedsantrag)" if record.channel == Channel.APPLICATION else "")
        + note,
        actor=by,
        person_id=record.person_id,
    )


# Auskunft


def export_person(person: Any) -> list[dict[str, Any]]:
    """Alle Einträge der Person, der älteste zuerst, ohne den Text der Vorlage. „Erziehungsberechtigt“ nur, wenn auf
    der Gast-Seite für eine minderjährige Person geantwortet wurde."""
    rows = ConsentRecord.objects.filter(person=person).select_related("version__template")
    exported = []
    for row in rows.order_by("recorded_at", "pk"):
        entry: dict[str, Any] = {
            "Vorlage": row.version.template.name,
            "Version": row.version.number,
            "Eingewilligt": "Ja" if row.granted else "Nein",
            "Am": timezone.localtime(row.recorded_at).isoformat(),
            "Weg": row.get_channel_display(),
            "Erfasst von": row.recorded_by_name,
        }
        if row.guardian_name:
            entry["Erziehungsberechtigt"] = row.guardian_name
        exported.append(entry)
    return exported
