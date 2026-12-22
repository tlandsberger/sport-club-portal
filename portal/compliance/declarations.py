"""Erklärungen (Spec 5.3): abgeben, auf Papier erfassen, löschen und ihr Stand. Gültig ist eine Abgabe, wenn seit ihrer
Version kein geänderter Inhalt dazugekommen ist, bei „je Kalenderjahr“ nur für das laufende Jahr (Ortszeit)."""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.urls import reverse
from django.utils import timezone

from portal.core import audit
from portal.core.audit import Area
from portal.events import visibility
from portal.notifications.services import send_mail
from portal.people import rights as people_rights
from portal.people import services as people
from portal.people.models import Person

from . import catalog, rights, status
from .models import Channel, Cycle, Declaration, Kind, Template, TemplateVersion

logger = logging.getLogger(__name__)


class DeclarationError(Exception):
    """Verstoß gegen eine Regel; der Text ist für die Oberfläche."""


def answerers_of(person_ids: Collection[int]) -> dict[int, list[Any]]:
    """Je Person die Benutzer, die für sie antworten (Ruling R6): der eigene aktive Benutzer, wenn die Person nicht
    bekannt minderjährig ist (ohne Geburtsdatum zählt als nicht bekannt), sonst die aktiven Benutzer der Vertreter.
    Feste Zahl Abfragen."""

    def active(person: Person) -> Any:
        user = getattr(person, "user", None)
        return user if user is not None and user.is_active else None

    persons = Person.objects.filter(pk__in=person_ids).select_related("user")
    found = {}
    for person in persons.prefetch_related("representatives__representative__user"):
        own = active(person)
        if own is not None and (person.birth_date is None or people.is_adult(person)):
            found[person.pk] = [own]
        else:
            users = (active(rep.representative) for rep in person.representatives.all())
            found[person.pk] = [user for user in users if user is not None]
    return found


def answerers(person: Person) -> list[Any]:
    """Wer für die Person antworten darf und die Bestätigung bekommt."""
    return answerers_of([person.pk]).get(person.pk, [])


def can_answer(user: Any, person: Person) -> bool:
    return people_rights.person_of(user) is not None and user in answerers(person)


# Stand


def _content_since(templates: Iterable[Template]) -> dict[int, int]:
    """Je Vorlage die Nummer der jüngsten Version mit geändertem Inhalt."""
    rows = (
        TemplateVersion.objects.filter(template__in=templates, content_changed=True)
        .order_by()
        .values_list("template_id")
        .annotate(Max("number"))
    )
    return dict(rows)


def answers(
    templates: Sequence[Template], person_ids: Collection[int], today: date
) -> dict[tuple[int, int], status.Answer]:
    """Gültige Abgaben für ``status.register_answers``, in zwei Abfragen."""
    by_pk = {template.pk: template for template in templates}
    since = _content_since(templates)
    rows = Declaration.objects.filter(version__template__in=templates, person_id__in=person_ids)
    found = {}
    for row in rows.select_related("version").order_by("version__number", "given_at", "pk"):
        template = by_pk[row.version.template_id]
        yearly = template.cycle == Cycle.YEARLY
        if row.version.number < since.get(template.pk, 0) or (yearly and row.year != today.year):
            continue
        until = date(today.year, 12, 31) if yearly else None
        found[(template.pk, row.person_id)] = status.Answer(status.State.VALID, until, row)
    return found


def answered_versions(versions: Sequence[TemplateVersion]) -> Iterable[int]:
    """Versionen mit Abgaben (``catalog.register_usage``)."""
    return Declaration.objects.filter(version__in=versions).values_list("version_id", flat=True).distinct()


def entry_for(person: Person, template: Template, today: date | None = None) -> status.Entry | None:
    """Stand der Erklärung, wenn sie von der Person verlangt wird."""
    if template.kind != Kind.DECLARATION:
        return None
    return next((e for e in status.for_person(person, today) if e.template.pk == template.pk), None)


# Abgeben, erfassen, löschen


def _demanded(person: Person, template: Template, today: date) -> status.Entry:
    entry = entry_for(person, template, today)
    if entry is None:
        raise DeclarationError("Diese Erklärung wird von der Person nicht verlangt.")
    return entry


def _year(template: Template, day: date) -> int | None:
    return day.year if template.cycle == Cycle.YEARLY else None


def _create(**fields: Any) -> Declaration:
    """Anlegen; ein gleichzeitiger zweiter Klick scheitert an der Eindeutigkeit."""
    try:
        with transaction.atomic():
            return Declaration.objects.create(**fields)
    except IntegrityError:
        raise DeclarationError("Die Erklärung ist schon abgegeben.") from None


@transaction.atomic
def give(
    person: Person, template: Template, by: Any, today: date | None = None, *, read_version: int | None = None
) -> Declaration:
    """Aktuelle Version abgeben. ``read_version`` ist die angezeigte Nummer: Kam inzwischen eine neue dazu, zählt
    die Abgabe nicht."""
    if not can_answer(by, person):
        raise PermissionDenied
    today = today or timezone.localdate()
    entry = _demanded(person, template, today)
    if entry.state == status.State.VALID:
        raise DeclarationError("Die Erklärung ist schon abgegeben.")
    version = catalog.current_version(entry.template)
    if version is None:  # pragma: no cover – verlangt wird nur, was eine Version hat
        raise DeclarationError("Die Vorlage hat noch keine Version.")
    if read_version is not None and read_version != version.number:
        raise DeclarationError("Es gibt inzwischen eine neue Version. Lies sie und gib die Erklärung dann ab.")
    own = people_rights.person_of(by)
    declaration = _create(
        person=person,
        version=version,
        year=_year(entry.template, today),
        given_at=timezone.now(),
        given_by=by,
        given_by_name=str(own),
        channel=Channel.PORTAL,
    )
    _log("declaration_give", "abgegeben", declaration, by)
    _confirm(declaration)
    return declaration


@transaction.atomic
def record_paper(person: Person, template: Template, by: Any, given_on: date, today: date | None = None) -> Declaration:
    """Auf Papier abgegebene Erklärung nachtragen (nur Leiter). Sie gilt für die Version, die am Tag der
    Unterschrift aktuell war, sonst (älter als das Portal) für die erste."""
    if not rights.can_record(by, template, person):
        raise PermissionDenied
    today = today or timezone.localdate()
    if given_on > today:
        raise DeclarationError("Das Datum liegt in der Zukunft.")
    template = _demanded(person, template, today).template
    versions = list(template.versions.order_by("number"))
    version = next((v for v in reversed(versions) if timezone.localtime(v.created_at).date() <= given_on), versions[0])
    year = _year(template, given_on)
    existing = Declaration.objects.filter(person=person, version__template=template, year=year)
    since = _content_since([template]).get(template.pk, 0)
    if existing.filter(version=version).exists() or existing.filter(version__number__gte=since).exists():
        raise DeclarationError("Für diese Person ist die Erklärung schon erfasst.")
    declaration = _create(
        person=person,
        version=version,
        year=year,
        given_at=timezone.make_aware(datetime.combine(given_on, time(12))),
        channel=Channel.PAPER,
        recorded_by_name=str(people_rights.person_of(by)),
    )
    _log("declaration_paper", "auf Papier erfasst", declaration, by)
    _confirm(declaration)
    return declaration


@transaction.atomic
def delete(declaration: Declaration, by: Any) -> None:
    """Falsche Erfassung löschen (nur Leiter)."""
    if not rights.can_record(by, declaration.version.template, declaration.person):
        raise PermissionDenied
    _log("declaration_delete", "gelöscht", declaration, by)
    declaration.delete()


def _log(action: str, verb: str, declaration: Declaration, by: Any) -> None:
    version = declaration.version
    year = f" für {declaration.year}" if declaration.year else ""
    audit.log(
        Area.COMPLIANCE,
        action,
        f"{declaration.person}: Erklärung „{version.template}“ (Version {version.number}){year} {verb}",
        actor=by,
        person_id=declaration.person_id,
    )


def _confirm(declaration: Declaration) -> None:
    """Bestätigung als Beleg direkt per Mail an die Person bzw. ihre Vertreter, nach dem Commit und ohne den Text
    der Vorlage. Ein Fehler beim Versand macht die Abgabe nicht ungültig."""
    version = declaration.version
    template, person = version.template, declaration.person
    day = f"{timezone.localtime(declaration.given_at):%d.%m.%Y}"
    year = f", für das Jahr {declaration.year}" if declaration.year else ""
    what = f"die Erklärung „{template}“ (Version {version.number}{year})"
    if declaration.channel == Channel.PAPER:
        body = f"{person}: {declaration.recorded_by_name} hat {what} als am {day} auf Papier abgegeben erfasst."
    else:
        body = f"{person}: {declaration.given_by_name} hat {what} am {day} abgegeben."
    url = reverse("compliance_my_records")

    def send() -> None:
        for user in answerers(person):
            try:
                send_mail(user, f"Erklärung abgegeben: {template}", body, url, department=template.department)
            except Exception:
                logger.exception("Bestätigung der Erklärung %s nicht versendet", declaration.pk)

    transaction.on_commit(send)


# „Meine Nachweise“


@dataclass(frozen=True)
class PersonRecords:
    person: Person
    declarations: list[status.Entry]
    proofs: list[status.Entry]
    allowed: bool  # darf für die Person antworten


def my_records(user: Any, today: date | None = None) -> list[PersonRecords]:
    """Je eigener und vertretener Person die verlangten Erklärungen und Nachweise; Personen ohne fallen weg. Feste
    Zahl Abfragen."""
    persons = visibility.own_persons(user)
    entries = status.for_persons(persons, today)
    users = answerers_of([person.pk for person in persons])
    result = []
    for person in persons:
        wanted = entries.get(person.pk, [])
        given = [e for e in wanted if e.template.kind == Kind.DECLARATION]
        proofs = [e for e in wanted if e.template.kind == Kind.PROOF]
        if given or proofs:
            result.append(PersonRecords(person, given, proofs, user in users.get(person.pk, [])))
    return result


def has_records(user: Any) -> bool:
    """Menüpunkt „Meine Nachweise“: Wird von der eigenen oder einer vertretenen Person etwas verlangt? Feste Zahl
    Abfragen."""
    if people_rights.person_of(user) is None:
        return False
    return status.demands_from(
        lambda: [person.pk for person in visibility.own_persons(user)], [Kind.DECLARATION, Kind.PROOF]
    )


# Auskunft


def export_person(person: Any) -> list[dict[str, Any]]:
    rows = Declaration.objects.filter(person=person).select_related("version__template").order_by("given_at", "pk")
    return [
        {
            "Vorlage": row.version.template.name,
            "Version": row.version.number,
            "Bezugsjahr": row.year,
            "Abgegeben am": timezone.localtime(row.given_at).isoformat(),
            "Abgegeben von": row.given_by_name,
            "Weg": row.get_channel_display(),
            "Erfasst von": row.recorded_by_name,
        }
        for row in rows
    ]
