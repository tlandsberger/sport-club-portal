"""Austritt nach den Kündigungsregeln: Austrittsdatum berechnen, Austritt erklären (wirkt sofort, ohne Freigabe),
Datum ändern, zurücknehmen und zur Kenntnis nehmen. Mitgliedschaften ändern sich nur über ``people.services``
(``leave_club``, ``leave_department``, ``change_left_on``, ``undo_leave``).

Ändern, Zurücknehmen und Zur-Kenntnis-Nehmen nur Vereinsleiter (``rights.is_head``); Erklären nach
``rights.can_declare``. Alle Änderungen in einer Transaktion (SQLite ``IMMEDIATE``): Zwei gleichzeitige Erklärungen
für dieselbe Mitgliedschaft laufen nacheinander, die zweite bekommt „Der Austritt ist bereits erklärt.“"""

from __future__ import annotations

import calendar
import logging
from datetime import date
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from portal.accounts.services import greeting, send_template_mail
from portal.club.models import Department
from portal.core import audit
from portal.core.models import Area
from portal.people import services as people
from portal.people.models import ClubMembership, DepartmentMembership, Person
from portal.people.services import MembershipError

from . import rights, signals
from .changes import own_changes
from .models import NoticePeriod, NoticeRule, Resignation

logger = logging.getLogger(__name__)

ALREADY_DECLARED = "Der Austritt ist bereits erklärt."
NO_RULE = "Für den Verein sind noch keine Kündigungsregeln gespeichert. Wende dich bitte an die Vereinsleitung."
PERIOD_MONTHS = {NoticePeriod.MONTH: 1, NoticePeriod.QUARTER: 3, NoticePeriod.HALF_YEAR: 6, NoticePeriod.YEAR: 12}

can_declare = rights.can_declare


def _fmt(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _where(department: Department | None) -> str:
    return "dem Verein" if department is None else f"der Abteilung {department.name}"


# Austrittsdatum


def notice_rule_for(department: Department | None) -> NoticeRule | None:
    """Kündigungsregeln für einen Austritt: die abweichenden der Abteilung, sonst die des Vereins; ``None``, wenn der
    Verein noch keine gespeichert hat."""
    if department is not None:
        own = NoticeRule.objects.filter(department=department).first()
        if own is not None:
            return own
    return NoticeRule.objects.filter(department__isnull=True).first()


def _add_months(day: date, months: int) -> date:
    """``day`` plus ``months`` Monate; gibt es den Tag im Zielmonat nicht, dessen letzter Tag."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _period_end(day: date, period: str) -> date:
    """Letzter Tag des Monats, Quartals, Halbjahres bzw. Jahres, in dem ``day`` liegt."""
    size = PERIOD_MONTHS[NoticePeriod(period)]
    month = ((day.month - 1) // size + 1) * size
    return date(day.year, month, calendar.monthrange(day.year, month)[1])


def date_for_rule(rule: NoticeRule, received: date) -> date:
    """Letzter Tag des Termins, der am oder nach Eingang plus Frist zuerst endet."""
    return _period_end(_add_months(received, rule.months), rule.period)


def leave_date(department: Department | None, received: date) -> date:
    """Austrittsdatum für einen Austritt aus dem Verein (``None``) bzw. der Abteilung, eingegangen am ``received``,
    nach ``notice_rule_for``. Ohne Kündigungsregeln ``MembershipError``."""
    rule = notice_rule_for(department)
    if rule is None:
        raise MembershipError(NO_RULE)
    return date_for_rule(rule, received)


def preview(person: Person, department: Department | None, received: date | None = None) -> date:
    """Austrittsdatum, das ``declare`` heute eintragen würde (für die Vorschau): bei einer Abteilung höchstens das
    Datum eines schon erklärten Vereinsaustritts."""
    day = leave_date(department, received or timezone.localdate())
    if department is not None:
        club = ClubMembership.objects.filter(person=person).first()
        if club is not None and club.left_on is not None and club.left_on < day:
            return club.left_on
    return day


# Erklären


def _active(queryset: Any) -> Any:
    return queryset.filter(withdrawn_at__isnull=True)


@own_changes()
def declare(person: Person, department: Department | None, *, by: Any, received: date | None = None) -> Resignation:
    """Austritt aus dem Verein (``department`` leer) bzw. einer Abteilung erklären; wirkt sofort zum Datum nach den
    Kündigungsregeln (``received``: Eingang, ohne Angabe heute – abweichend tragen das nur Vereinsleiter ein). Der
    Austritt aus dem Verein beendet alle Abteilungen zum selben Datum. Danach Eingangsbestätigung per Mail."""
    if not rights.can_declare(by, person):
        raise PermissionDenied
    day = received or timezone.localdate()
    with transaction.atomic():
        if department is None:
            found = _declare_club(person, day, by)
        else:
            found = _declare_department(person, department, day, by)
        signals.resignation_declared.send(sender=Resignation, resignation=found, by=by)
    transaction.on_commit(lambda: _send_confirmation(found))
    return found


def _entered_by(by: Any, person: Person) -> dict[str, Any]:
    """Von der Vereinsleitung eingetragen (``by_head``), wenn nur das Recht als Vereinsleiter den Austritt erlaubt;
    dann gilt er gleich als zur Kenntnis genommen (nicht in „Zu tun“)."""
    if rights.acts_for(by, person):
        return {"by_head": False}
    return {"by_head": True, "acknowledged_at": timezone.now()}


def _declare_club(person: Person, received: date, by: Any) -> Resignation:
    membership = ClubMembership.objects.filter(person=person).first()
    today = timezone.localdate()
    if membership is None or (membership.left_on is not None and membership.left_on < today):
        raise MembershipError(f"{person} ist kein Vereinsmitglied.")
    if membership.left_on is not None:
        raise MembershipError(ALREADY_DECLARED)
    left_on = leave_date(None, received)
    # Auch Zeiten, die schon zum selben Tag enden (z. B. von der Vereinsverwaltung beendet): mit eigenem Datum in
    # der Liste, damit Verlegen und Zurücknehmen sie nicht für vom Verein beendet halten.
    later = person.department_memberships.filter(left_on__isnull=True) | person.department_memberships.filter(
        left_on__gte=left_on
    )
    ended = [
        {"id": period.pk, "left_on": period.left_on.isoformat() if period.left_on else None}
        for period in later.order_by("joined_on", "pk")
    ]
    people.leave_club(person, left_on, by)
    found = Resignation.objects.create(
        person=person,
        received_on=received,
        left_on=left_on,
        joined_on=membership.joined_on,
        declared_by=by,
        ended_departments=ended,
        **_entered_by(by, person),
    )
    _sync_department_resignations(person)
    _log("resignation_declare", f"Austritt von {person} aus dem Verein zum {_fmt(left_on)} erklärt", found, by)
    return found


def _declare_department(person: Person, department: Department, received: date, by: Any) -> Resignation:
    today = timezone.localdate()
    current = (
        DepartmentMembership.objects.filter(person=person, department=department)
        .exclude(left_on__lt=today)
        .order_by("-joined_on")
        .first()
    )
    if current is None:
        raise MembershipError(f"{person} ist nicht Mitglied in {department}.")
    club = ClubMembership.objects.filter(person=person).first()
    club_left = club.left_on if club is not None else None
    ends_with_club = current.left_on is not None and current.left_on == club_left
    if _active(current.resignations.all()).exists() or (current.left_on is not None and not ends_with_club):
        raise MembershipError(ALREADY_DECLARED)
    own = leave_date(department, received)
    left_on = min(own, club_left) if club_left is not None else own
    if current.left_on is None:
        people.leave_department(current, left_on, by)
    elif left_on != current.left_on:
        people.change_left_on(current, left_on, by)
    _set_restore_date(current, own)
    found = Resignation.objects.create(
        person=person,
        department=department,
        department_membership=current,
        received_on=received,
        left_on=left_on,
        joined_on=current.joined_on,
        declared_by=by,
        **_entered_by(by, person),
    )
    text = f"Austritt von {person} aus {department} zum {_fmt(left_on)} erklärt"
    _log("resignation_declare", text, found, by)
    return found


def _set_restore_date(membership: DepartmentMembership, day: date | None) -> None:
    """Ein laufender Vereinsaustritt, der diese Abteilung beendet hat, stellt sie beim Zurücknehmen auf ``day``
    wieder her (das eigene Datum der Abteilung bzw. ``None`` = offen). Endet die Abteilung mit dem Verein, ohne in
    seiner Liste zu stehen (nach der Erklärung beigetreten), wird sie nachgetragen."""
    value = day.isoformat() if day is not None else None
    for club in _active(Resignation.objects.filter(person=membership.person, department__isnull=True)):
        entries = [dict(entry) for entry in club.ended_departments]
        changed = False
        listed = False
        for entry in entries:
            if entry.get("id") == membership.pk:
                listed = True
                if entry.get("left_on") != value:
                    entry["left_on"] = value
                    changed = True
        if not listed and membership.left_on == club.left_on:
            entries.append({"id": membership.pk, "left_on": value})
            changed = True
        if changed:
            club.ended_departments = entries
            club.save(update_fields=["ended_departments"])


def follow_department_change(membership: DepartmentMembership, day: date | None) -> None:
    """Das Ende der Abteilung wurde außerhalb der Mitgliedschaft gesetzt (``day``) bzw. zurückgenommen (``None``):
    Ein laufender Vereinsaustritt, der sie beendet hat, stellt beim Zurücknehmen diesen Stand her."""
    _set_restore_date(membership, day)


def _sync_department_resignations(person: Person) -> None:
    """Datum laufender Abteilungsaustritte an die Mitgliedschaft angleichen (nachdem der Verein sie verschoben hat)."""
    rows = _active(Resignation.objects.filter(person=person, department_membership__isnull=False))
    for row in rows.select_related("department_membership"):
        period = row.department_membership
        if period is not None and period.left_on is not None and period.left_on != row.left_on:
            row.left_on = period.left_on
            row.save(update_fields=["left_on"])


def _log(action: str, text: str, found: Resignation, by: Any, changes: dict[str, Any] | None = None) -> None:
    audit.log(Area.MEMBERSHIP, action, text, actor=by, person_id=found.person_id, changes=changes)


# Vereinsleitung


def _require_head(by: Any) -> None:
    if not rights.is_head(by):
        raise PermissionDenied


NOT_CURRENT = (
    "Dieser Austritt gilt nicht mehr: Die Mitgliedschaft wurde inzwischen geändert (z. B. Wiedereintritt oder ein "
    "neuer Austritt)."
)


def _club_of(person: Person) -> ClubMembership | None:
    try:
        return person.club_membership
    except ClubMembership.DoesNotExist:
        return None


def _matches(found: Resignation, *, fresh: bool = False) -> bool:
    """Passt das Datum des Austritts noch zur Mitgliedschaft (Verein bzw. Abteilung)? ``fresh``: aus der Datenbank
    statt aus mitgeladenen Objekten."""
    if found.department_id is None:
        club = ClubMembership.objects.filter(person_id=found.person_id).first() if fresh else _club_of(found.person)
        return club is not None and club.left_on == found.left_on
    period = found.department_membership
    if fresh and found.department_membership_id is not None:
        period = DepartmentMembership.objects.filter(pk=found.department_membership_id).first()
    return period is not None and period.left_on == found.left_on


def is_current(found: Resignation) -> bool:
    """Ist das der geltende Austritt? Nicht zurückgenommen, das Datum steht noch an der Mitgliedschaft, und beim
    Verein gibt es keinen jüngeren, nicht zurückgenommenen Vereinsaustritt. Nur dieser lässt sich ändern oder
    zurücknehmen (ein alter Austritt nach einem Wiedereintritt nicht)."""
    if found.withdrawn_at is not None or not _matches(found, fresh=True):
        return False
    if found.department_id is not None:
        return True
    newer = _active(Resignation.objects.filter(person_id=found.person_id, department__isnull=True)).filter(
        pk__gt=found.pk
    )
    return not newer.exists()


def current_ids(rows: list[Resignation]) -> set[int]:
    """``is_current`` für eine Liste aller Austritte ohne weitere Abfragen (``person__club_membership`` und
    ``department_membership`` mitgeladen)."""
    newest: dict[int, int] = {}
    for row in rows:
        if row.department_id is None and row.withdrawn_at is None:
            newest[row.person_id] = max(newest.get(row.person_id, 0), row.pk)
    return {
        row.pk
        for row in rows
        if row.withdrawn_at is None
        and _matches(row)
        and (row.department_id is not None or newest.get(row.person_id) == row.pk)
    }


def _require_open(found: Resignation) -> None:
    if found.withdrawn_at is not None:
        raise MembershipError("Der Austritt ist bereits zurückgenommen.")
    if not is_current(found):
        raise MembershipError(NOT_CURRENT)


def acknowledge(found: Resignation, *, by: Any) -> None:
    """Neuen Austritt zur Kenntnis nehmen (verschwindet aus „Zu tun“)."""
    _require_head(by)
    with transaction.atomic():
        found.refresh_from_db()
        if found.acknowledged_at is not None:
            return
        found.acknowledged_at = timezone.now()
        found.save(update_fields=["acknowledged_at"])
        text = f"Austritt von {found.person} aus {_where(found.department)} zur Kenntnis genommen"
        _log("resignation_acknowledge", text, found, by)


def _period(entry: dict[str, Any]) -> DepartmentMembership | None:
    return DepartmentMembership.objects.filter(pk=int(entry.get("id") or 0)).first()


def _restore_date(entry: dict[str, Any]) -> date | None:
    value = entry.get("left_on")
    return date.fromisoformat(value) if value else None


def _track_departments(found: Resignation, *, cut: date | None = None) -> None:
    """Vor dem Ändern bzw. Zurücknehmen eines Vereinsaustritts alle Abteilungszeiten in ``ended_departments``
    aufnehmen, die er betrifft, damit sie richtig wiederhergestellt werden: Zeiten, die mit dem bisherigen
    Vereinsdatum enden, ohne in der Liste zu stehen – das hat der Vereinsaustritt gesetzt (nach der Erklärung
    beigetreten, ``join_department`` übernimmt sein Datum); unabhängig zum selben Tag beendete Zeiten stehen seit der
    Erklärung mit eigenem Datum in der Liste –, offen bzw. mit dem Datum einer eigenen Abteilungserklärung; und beim
    Vorziehen auf ``cut`` Zeiten, die später enden würden, mit ihrem bisherigen Datum."""
    entries = [dict(entry) for entry in found.ended_departments]
    listed: set[int] = {int(entry["id"]) for entry in entries if entry.get("id") is not None}
    periods = found.person.department_memberships.exclude(pk__in=listed)
    own_dates = {
        row.department_membership_id: row.left_on
        for row in _active(Resignation.objects.filter(person=found.person, department_membership__isnull=False))
    }
    for period in periods.filter(left_on=found.left_on).order_by("joined_on", "pk"):
        own = own_dates.get(period.pk)
        entries.append({"id": period.pk, "left_on": own.isoformat() if own else None})
        listed.add(period.pk)
    if cut is not None:
        for period in periods.filter(left_on__gte=cut).exclude(pk__in=listed).order_by("joined_on", "pk"):
            entries.append({"id": period.pk, "left_on": period.left_on.isoformat() if period.left_on else None})
    if entries != found.ended_departments:
        found.ended_departments = entries
        found.save(update_fields=["ended_departments"])


@own_changes()
def change_date(found: Resignation, left_on: date, *, by: Any) -> None:
    """Austrittsdatum ändern (z. B. Korrektur nach Rücksprache). Verein: Die durch diesen Austritt beendeten
    Abteilungen enden mit dem neuen Datum, höchstens zu ihrem eigenen Datum."""
    _require_head(by)
    with transaction.atomic():
        found.refresh_from_db()
        _require_open(found)
        old = found.left_on
        if left_on == old:
            return
        person = found.person
        if found.department is None:
            _track_departments(found, cut=left_on)
            people.change_left_on(ClubMembership.objects.get(person=person), left_on, by)
            for entry in found.ended_departments:
                period = _period(entry)
                own = _restore_date(entry)
                target = left_on if own is None else min(own, left_on)
                if period is not None and period.left_on != target:
                    people.change_left_on(period, target, by)
            _sync_department_resignations(person)
        else:
            period = found.department_membership
            if period is None:
                raise MembershipError("Die Abteilungsmitgliedschaft gibt es nicht mehr.")
            people.change_left_on(period, left_on, by)
            _set_restore_date(period, left_on)
        found.left_on = left_on
        found.save(update_fields=["left_on"])
        changes = audit.diff({"left_on": old}, {"left_on": left_on}, audit.labels_for(Resignation, ["left_on"]))
        text = f"Austritt von {person} aus {_where(found.department)} auf den {_fmt(left_on)} geändert"
        _log("resignation_change", text, found, by, changes)
        signals.resignation_date_changed.send(sender=Resignation, resignation=found, by=by)
    transaction.on_commit(lambda: _send_change(found, withdrawn=False))


@own_changes()
def withdraw(found: Resignation, *, by: Any) -> None:
    """Austritt zurücknehmen, nur bis zum Austrittsdatum. Verein: stellt die Vereinsmitgliedschaft und genau die
    Abteilungen wieder her, die dieser Austritt beendet bzw. vorgezogen hat."""
    _require_head(by)
    with transaction.atomic():
        found.refresh_from_db()
        _require_open(found)
        person = found.person
        if found.department is None:
            _track_departments(found)
            people.undo_leave(ClubMembership.objects.get(person=person), by)
            for entry in found.ended_departments:
                period = _period(entry)
                if period is None or period.left_on is None:
                    continue
                own = _restore_date(entry)
                if own is None:
                    people.undo_leave(period, by)
                elif own != period.left_on:
                    people.change_left_on(period, own, by)
            _sync_department_resignations(person)
        else:
            period = found.department_membership
            if period is None:
                raise MembershipError("Die Abteilungsmitgliedschaft gibt es nicht mehr.")
            people.undo_leave(period, by)
            _set_restore_date(period, None)
        found.withdrawn_at = timezone.now()
        found.save(update_fields=["withdrawn_at"])
        text = f"Austritt von {person} aus {_where(found.department)} zum {_fmt(found.left_on)} zurückgenommen"
        _log("resignation_withdraw", text, found, by)
        signals.resignation_withdrawn.send(sender=Resignation, resignation=found, by=by)
    transaction.on_commit(lambda: _send_change(found, withdrawn=True))


# Eingangsbestätigung


def _addresses(person: Person) -> list[tuple[Person | None, str]]:
    """Empfänger der Eingangsbestätigung: der eigene aktive Benutzer und die aktiven Benutzer der Vertreter; ohne
    solche die E-Mail-Adresse der Person."""
    found: list[tuple[Person | None, str]] = []
    own = getattr(person, "user", None)
    if own is not None and own.is_active and own.email:
        found.append((person, own.email))
    for rep in person.representatives.select_related("representative__user"):
        user = getattr(rep.representative, "user", None)
        if user is not None and user.is_active and user.email and user.email not in {mail for _, mail in found}:
            found.append((rep.representative, user.email))
    if not found and person.email:
        found.append((person, person.email))
    return found


def _context(found: Resignation) -> dict[str, Any]:
    ids = [entry["id"] for entry in found.ended_departments]
    periods = DepartmentMembership.objects.filter(pk__in=ids, left_on=found.left_on).select_related("department")
    return {
        "person": found.person,
        "where": "aus dem Verein" if found.department is None else f"aus der Abteilung {found.department.name}",
        "received_on": found.received_on,
        "left_on": found.left_on,
        "departments": [period.department.name for period in periods.order_by("department__position", "pk")],
    }


def _mail(found: Resignation, subject: str, template: str, context: dict[str, Any]) -> None:
    """Direkt per Mail an die Person bzw. ihre Vertreter (``_addresses``). Keine Bankdaten. Ein Fehler beim Versand
    macht die Änderung nicht ungültig."""
    for recipient, address in _addresses(found.person):
        try:
            send_template_mail(subject, template, {**context, "greeting": greeting(recipient)}, address)
        except Exception:
            logger.exception("Mail zum Austritt %s nicht versendet", found.pk)


def _send_confirmation(found: Resignation) -> None:
    """Eingangsbestätigung (Beleg): was, Eingang, Austritt zum, mitbeendete Abteilungen und der Hinweistext der
    Kündigungsregeln."""
    rule = notice_rule_for(found.department)
    context = {**_context(found), "hint": rule.text if rule is not None else ""}
    subject = f"Eingangsbestätigung: Austritt von {found.person}"
    _mail(found, subject, "membership/email/resignation_received", context)


def _send_change(found: Resignation, *, withdrawn: bool) -> None:
    """Mitteilung, dass die Vereinsleitung das Austrittsdatum geändert bzw. den Austritt zurückgenommen hat."""
    what = "Austritt zurückgenommen" if withdrawn else "Austrittsdatum geändert"
    context = {**_context(found), "withdrawn": withdrawn}
    _mail(found, f"{what}: {found.person}", "membership/email/resignation_changed", context)
