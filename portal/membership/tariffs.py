"""Tarife und Kündigungsregeln pflegen; Alter für Tarife und passende Tarife einer Person; Tarif einer Mitgliedschaft
zuordnen (``assign``). Rechte prüfen die Views bzw. die aufrufenden Services (``rights.is_head``)."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.people.models import ClubMembership, DepartmentMembership, Person

from .models import AgeMode, MembershipSettings, NoticeRule, Tariff, TariffAssignment

TARIFF_FIELDS = ["department", "name", "amount", "interval", "min_age", "max_age", "is_active", "position"]
RULE_FIELDS = ["months", "period", "text"]
CLUB_RULE_EXISTS = "Für den Verein gibt es schon Kündigungsregeln."
DEPARTMENT_RULE_EXISTS = "Für diese Abteilung gibt es schon Kündigungsregeln."


def owner_name(department: Department | None) -> str:
    return "des Vereins" if department is None else f"der Abteilung {department.name}"


def age_for_tariffs(person: Person, on: date, *, age_mode: str | None = None) -> int | None:
    """Alter für die Altersgrenzen der Tarife nach „Alter für Tarife“: „Jahrgang“ – Jahr von ``on`` minus
    Geburtsjahr (das Alter, das die Person in diesem Jahr erreicht); „Geburtsdatum“ – genaues Alter an ``on``. Ohne
    Geburtsdatum ``None``. ``age_mode``: die Einstellung, wenn sie schon geladen ist (Listen, ohne weitere Abfrage
    je Person)."""
    born = person.birth_date
    if born is None:
        return None
    years = on.year - born.year
    if (age_mode or MembershipSettings.load().age_mode) == AgeMode.YEAR:
        return years
    return years - ((on.month, on.day) < (born.month, born.day))


def fitting(department: Department | None, person: Person, on: date, *, age_mode: str | None = None) -> list[Tariff]:
    """Aktive Tarife des Vereins (``None``) bzw. der Abteilung, deren Altersgrenzen zur Person passen; ohne
    Geburtsdatum nur Tarife ohne Altersgrenze. ``age_mode`` wie bei ``age_for_tariffs``."""
    age = age_for_tariffs(person, on, age_mode=age_mode)
    return [item for item in Tariff.objects.filter(department=department, is_active=True) if item.fits_age(age)]


def _check_tariff(tariff: Tariff) -> None:
    tariff.full_clean()
    if tariff.min_age is not None and tariff.max_age is not None and tariff.min_age > tariff.max_age:
        raise ValidationError({"max_age": "Die Obergrenze darf nicht unter der Untergrenze liegen."})


@transaction.atomic
def save_tariff(tariff: Tariff, *, by: Any) -> Tariff:
    """Tarif anlegen oder ändern (geprüft, protokolliert)."""
    _check_tariff(tariff)
    is_new = tariff.pk is None
    stored = None if is_new else Tariff.objects.filter(pk=tariff.pk).first()
    before = {} if stored is None else audit.snapshot(stored, TARIFF_FIELDS)
    changes = audit.diff(before, audit.snapshot(tariff, TARIFF_FIELDS), audit.labels_for(Tariff, TARIFF_FIELDS))
    if not is_new and not changes:
        return tariff
    tariff.save()
    verb = "angelegt" if is_new else "geändert"
    audit.log(
        Area.MEMBERSHIP,
        "tariff_create" if is_new else "tariff_change",
        f"Tarif „{tariff.name}“ {owner_name(tariff.department)} {verb}",
        actor=by,
        changes=changes,
    )
    return tariff


def assigned(person: Person, department: Department | None) -> TariffAssignment | None:
    return TariffAssignment.objects.filter(person=person, department=department).select_related("tariff").first()


@transaction.atomic
def assign(
    person: Person, department: Department | None, tariff: Tariff, *, by: Any, since: date | None = None
) -> TariffAssignment:
    """Tarif der Vereinsmitgliedschaft (``department`` leer) bzw. der Abteilungsmitgliedschaft setzen oder ändern;
    je Mitgliedschaft höchstens einer. Der Tarif muss zur Mitgliedschaft gehören (sonst ``ValidationError``).
    ``since``: ab wann (Vorgabe heute; bei gleichem Tarif ändert ein anderes Datum nur „Seit“). Protokolliert mit
    Bezug auf die Person; unverändert: nichts."""
    if tariff.department_id != (department.pk if department is not None else None):
        raise ValidationError("Dieser Tarif gehört nicht zu dieser Mitgliedschaft.")
    found = TariffAssignment.objects.select_for_update().filter(person=person, department=department).first()
    if found is not None and found.tariff_id == tariff.pk and (since is None or since == found.since):
        return found
    day = since or (found.since if found is not None and found.tariff_id == tariff.pk else timezone.localdate())
    labels = {"tariff": "Tarif", "since": "Seit"}
    before = {} if found is None else {"tariff": found.tariff.name, "since": found.since}
    if found is None:
        found = TariffAssignment.objects.create(person=person, department=department, tariff=tariff, since=day)
    else:
        found.tariff, found.since = tariff, day
        found.save(update_fields=["tariff", "since"])
    where = "Verein" if department is None else department.name
    audit.log(
        Area.MEMBERSHIP,
        "tariff_assign",
        f"Tarif von „{person}“ ({where}): {tariff.name}",
        actor=by,
        person_id=person.pk,
        changes=audit.diff(before, {"tariff": tariff.name, "since": day}, labels)
        if before
        else {"Tarif": ["", tariff.name]},
    )
    return found


def review(on: date | None = None) -> list[TariffAssignment]:
    """„Tarif prüfen“: Tarife laufender Mitgliedschaften (am Tag ``on``, Vorgabe heute), deren Altersgrenze nach „Alter
    für Tarife“ nicht mehr zur Person passt – bei „Jahrgang“ ab dem 1. Januar, bei „Geburtsdatum“ ab dem Geburtstag.
    Ohne Geburtsdatum keine Aussage. Jede Zuordnung bekommt ``age``. Eine Abfrage, egal wie viele Personen (die
    Einstellung kommt per Unterabfrage mit; ``load`` würde sie beim ersten Aufruf sonst anlegen)."""
    day = on or timezone.localdate()
    current = Q(left_on__isnull=True) | Q(left_on__gte=day)
    club = ClubMembership.objects.filter(current, person=OuterRef("person"), joined_on__lte=day)
    department = DepartmentMembership.objects.filter(
        current, person=OuterRef("person"), department=OuterRef("department"), joined_on__lte=day
    )
    candidates = (
        TariffAssignment.objects.alias(member=Exists(club), in_department=Exists(department))
        .annotate(age_mode=Subquery(MembershipSettings.objects.filter(pk=1).values("age_mode")[:1]))
        .filter(person__birth_date__isnull=False)
        .filter(Q(tariff__min_age__isnull=False) | Q(tariff__max_age__isnull=False))
        .filter(Q(department__isnull=True, member=True) | Q(department__isnull=False, in_department=True))
        .select_related("person", "department", "tariff")
        .order_by("person__last_name", "person__first_name", "person_id", "department__position", "pk")
    )
    result: list[TariffAssignment] = []
    for item in candidates:
        mode = item.age_mode or AgeMode.YEAR
        item.age = age_for_tariffs(item.person, day, age_mode=mode)  # type: ignore[attr-defined]
        if not item.tariff.fits_age(item.age):  # type: ignore[attr-defined]
            result.append(item)
    return result


def club_notice_rule() -> NoticeRule:
    """Kündigungsregeln des Vereins; ungespeichert mit den Vorgaben, wenn es noch keine gibt."""
    return NoticeRule.objects.filter(department__isnull=True).first() or NoticeRule(department=None)


def department_notice_rule(department: Department) -> NoticeRule | None:
    return NoticeRule.objects.filter(department=department).first()


@transaction.atomic
def save_notice_rule(rule: NoticeRule, *, by: Any) -> NoticeRule:
    """Kündigungsregeln des Vereins oder einer Abteilung anlegen bzw. ändern (geprüft, protokolliert)."""
    rule.full_clean()
    stored = NoticeRule.objects.filter(pk=rule.pk).first() if rule.pk else None
    before = {} if stored is None else audit.snapshot(stored, RULE_FIELDS)
    changes = audit.diff(before, audit.snapshot(rule, RULE_FIELDS), audit.labels_for(NoticeRule, RULE_FIELDS))
    if stored is not None and not changes:
        return rule
    try:
        with transaction.atomic():
            rule.save()
    except IntegrityError as problem:
        # Gleichzeitiges erstes Speichern: Die Prüfung oben sah die andere Regel noch nicht.
        raise ValidationError(CLUB_RULE_EXISTS if rule.department_id is None else DEPARTMENT_RULE_EXISTS) from problem
    audit.log(
        Area.MEMBERSHIP,
        "notice_rule_change",
        f"Kündigungsregeln {owner_name(rule.department)} gespeichert",
        actor=by,
        changes=changes,
    )
    return rule


@transaction.atomic
def delete_notice_rule(rule: NoticeRule, *, by: Any) -> None:
    """Abweichende Kündigungsregeln einer Abteilung löschen (danach gelten die des Vereins). Die des Vereins bleiben."""
    if rule.department is None:
        raise ValueError("Die Kündigungsregeln des Vereins lassen sich nicht löschen.")
    department = rule.department
    rule.delete()
    audit.log(
        Area.MEMBERSHIP,
        "notice_rule_delete",
        f"Abweichende Kündigungsregeln {owner_name(department)} gelöscht",
        actor=by,
    )
