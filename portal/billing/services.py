"""Abrechnungen (Spec 5.2, 5.4): Monate je Person und Veranstalter berechnen, Einreichen mit Schnappschuss, Sperre,
Frist und Freibetrag.

- Ein **offener Monat** ist kein Datensatz: Er entsteht aus den Teilnahmen mit abrechnungsrelevanter Funktion, Status
  angemeldet und bestätigten Stunden. Veranstalter ist ``event.department`` (leer = Verein), der Monat folgt dem
  lokalen Datum des Beginns (``month_of``).
- **Einreichen** (``submit``) legt die Abrechnung mit einer Zeile je Einsatz an (Schnappschuss); eine zurückgegebene
  Abrechnung bekommt neue Zeilen und Summen, „verspätet“ bleibt.
- **Freigeben und Zurückgeben** (``approve``, ``send_back``) nur über ``people.rights.can_approve``; eine freigegebene
  Abrechnung zurückgeben merkt sich das Datum der ersetzten Freigabe (``corrected_from``).
- **Benachrichtigungen** (``notices``): Einreichen, Freigeben und Zurückgeben melden sich nach dem Commit.
- **Sperre** (``lock_reason``, bei ``events.locks.register_lock`` angemeldet): Eingereicht oder freigegeben sperrt den
  Monat der Person beim Veranstalter für Teilnahmen mit abrechnungsrelevanter Funktion.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from portal.club.models import Club, Department
from portal.core import audit
from portal.core.models import Area
from portal.events import organizers, schedules, visibility
from portal.events.models import Occurrence, Participation, ParticipationStatus
from portal.people import rights as people_rights
from portal.people.models import Person

from . import rights
from .models import LOCKING_STATUSES, Claim, ClaimLine, ClaimStatus, HourlyRate, SubmittedAs
from .rates import BillingError, rates_for

__all__ = [
    "LOCKED",
    "BillingError",
    "MonthLine",
    "MonthView",
    "OverviewRow",
    "add_months",
    "amount_for",
    "approve",
    "can_withdraw",
    "claim_queryset",
    "claim_view",
    "current_club",
    "deadline",
    "export_person",
    "lock_reason",
    "lock_reasons",
    "month_of",
    "months_for",
    "open_months",
    "open_organizers",
    "organizer_months",
    "send_back",
    "submit",
    "undecidable_count",
    "withdraw",
    "year_total",
]

LOCKED = "Die Abrechnung für diesen Monat ist eingereicht. Zum Nachtragen muss sie zurückgegeben werden."
ALREADY = "Die Abrechnung ist schon eingereicht."
CHANGED = "Die Stunden dieses Monats haben sich gerade geändert. Prüfe sie und reiche dann erneut ein."
CENT = Decimal("0.01")
REGISTERED = ParticipationStatus.REGISTERED


# Monat und Frist


def month_of(occurrence: Occurrence) -> date:
    """Monat des Termins: der Erste des Monats nach dem lokalen Datum des Beginns."""
    return timezone.localdate(occurrence.starts_at).replace(day=1)


def add_months(month: date, count: int) -> date:
    index = month.year * 12 + month.month - 1 + count
    return date(index // 12, index % 12 + 1, 1)


def current_club() -> Club | None:
    return Club.objects.filter(pk=1).first()


def deadline(month: date, club: Club | None = None) -> date | None:
    """Frist für den Monat: Tag ``billing_deadline_day`` im ``billing_deadline_months``-ten Folgemonat (Januar, Tag 5,
    3 Monate → 5. April); ohne Einstellung ``None``."""
    club = club if club is not None else current_club()
    if club is None or not club.billing_deadline_day or not club.billing_deadline_months:
        return None
    return add_months(month, club.billing_deadline_months).replace(day=club.billing_deadline_day)


def amount_for(minutes: int, rate: Decimal) -> Decimal:
    """Betrag einer Zeile: ``minutes / 60 * rate``, kaufmännisch auf Cent gerundet."""
    return (Decimal(minutes) * rate / Decimal(60)).quantize(CENT, rounding=ROUND_HALF_UP)


def _organizer_text(department: Department | None) -> str:
    return f"Abteilung {department}" if department else "Verein"


# Monate


@dataclass
class MonthLine:
    """Ein Einsatz im Monat: bei offenen Monaten aus der Teilnahme berechnet (``rate`` leer = kein Satz am Termintag),
    bei eingereichten aus dem Schnappschuss."""

    starts_at: datetime
    ends_at: datetime
    event_title: str
    function_name: str
    minutes: int
    rate: Decimal | None
    amount: Decimal | None
    participation: Participation | None = None
    rate_ref: HourlyRate | None = None


@dataclass
class OverviewRow:
    function_name: str
    rate: Decimal
    minutes: int = 0
    amount: Decimal = Decimal("0.00")


@dataclass
class MonthView:
    person: Person
    department: Department | None
    month: date
    lines: list[MonthLine] = field(default_factory=list)
    overview: list[OverviewRow] = field(default_factory=list)
    total_minutes: int = 0
    total_amount: Decimal = Decimal("0.00")
    claim: Claim | None = None
    missing_rates: list[str] = field(default_factory=list)
    unconfirmed: list[Participation] = field(default_factory=list)
    deadline: date | None = None
    can_submit: bool = False
    can_withdraw: bool = False
    reason: str = ""
    hints: list[str] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.claim is None or self.claim.status == ClaimStatus.RETURNED

    @property
    def missing_text(self) -> str:
        """Hinweis auf Zeilen ohne Satz am Termintag, sonst leer."""
        if not self.missing_rates:
            return ""
        return (
            f"Für {', '.join(self.missing_rates)} gibt es keinen Stundensatz. Leiter tragen ihn unter „Stundensätze“ "
            "ein."
        )

    @property
    def scope(self) -> str:
        return organizers.scope_of(self.department)


def _billable_rows(person: Person) -> Any:
    """Einsätze der Person mit abrechnungsrelevanter Funktion, Status angemeldet."""
    return Participation.objects.filter(person=person, function__is_billable=True, status=REGISTERED).select_related(
        "occurrence__event__department", "function", "person"
    )


def _in_month(rows: Any, department: Department | None, month: date) -> Any:
    """Nur Termine des Veranstalters im Monat (Ortszeit)."""
    return rows.filter(
        occurrence__event__department=department,
        occurrence__starts_at__gte=_start(month),
        occurrence__starts_at__lt=_start(add_months(month, 1)),
    )


def _confirmed(rows: Any) -> list[Participation]:
    """Bestätigte Einsätze; auch an später abgesagten Terminen (bestätigt wird nur vor der Absage)."""
    return list(rows.filter(confirmed_at__isnull=False).order_by("occurrence__starts_at", "pk"))


def _unconfirmed(rows: Any) -> list[Participation]:
    """Vergangene, unbestätigte Einsätze (wie ``events.trainers.open_confirmations``)."""
    rows = rows.filter(
        confirmed_at__isnull=True, occurrence__starts_at__lte=timezone.now(), occurrence__cancelled_at__isnull=True
    )
    return list(rows.order_by("occurrence__starts_at", "pk"))


def _start(month: date) -> datetime:
    """Beginn des Monats in Ortszeit."""
    return schedules.local_datetime(month, time.min)


def _rate_of(found: dict[tuple[int, int], list[HourlyRate]], row: Participation, day: date) -> HourlyRate | None:
    for rate in found.get((row.person_id, row.function_id or 0), []):
        if rate.valid_from <= day:
            return rate
    return None


def _computed_line(row: Participation, found: dict[tuple[int, int], list[HourlyRate]]) -> MonthLine:
    occurrence = row.occurrence
    day = timezone.localdate(occurrence.starts_at)
    rate = _rate_of(found, row, day)
    minutes = row.minutes or 0
    return MonthLine(
        starts_at=occurrence.starts_at,
        ends_at=occurrence.ends_at,
        event_title=occurrence.event.title,
        function_name=row.function.name if row.function else "",
        minutes=minutes,
        rate=rate.amount if rate else None,
        amount=amount_for(minutes, rate.amount) if rate else None,
        participation=row,
        rate_ref=rate,
    )


def _snapshot_line(line: ClaimLine) -> MonthLine:
    return MonthLine(
        starts_at=line.starts_at,
        ends_at=line.ends_at,
        event_title=line.event_title,
        function_name=line.function_name,
        minutes=line.minutes,
        rate=line.rate,
        amount=line.amount,
        participation=line.participation,
        rate_ref=line.rate_ref,
    )


def _overview(lines: list[MonthLine]) -> list[OverviewRow]:
    """Eine Zeile je Funktion und Satz (ein Satzwechsel im Monat ergibt zwei Zeilen); ohne Satz nicht enthalten."""
    rows: dict[tuple[str, Decimal], OverviewRow] = {}
    for line in lines:
        if line.rate is None or line.amount is None:
            continue
        key = (line.function_name, line.rate)
        entry = rows.setdefault(key, OverviewRow(function_name=line.function_name, rate=line.rate))
        entry.minutes += line.minutes
        entry.amount += line.amount
    return sorted(rows.values(), key=lambda row: (row.function_name, row.rate))


def _fill(view: MonthView, today: date) -> MonthView:
    """Summen, fehlende Sätze und ob (und warum nicht) eingereicht werden kann."""
    view.overview = _overview(view.lines)
    view.total_minutes = sum(line.minutes for line in view.lines)
    view.total_amount = sum((line.amount or Decimal("0.00") for line in view.lines), Decimal("0.00"))
    if not view.is_open:
        view.total_minutes = view.claim.total_minutes if view.claim else view.total_minutes
        view.total_amount = view.claim.total_amount if view.claim else view.total_amount
        return view
    view.missing_rates = [
        f"„{line.function_name}“ am {timezone.localdate(line.starts_at):%d.%m.%Y}"
        for line in view.lines
        if line.rate is None
    ]
    following = add_months(view.month, 1)
    if today < following:
        view.reason = f"Einreichen geht ab dem {following:%d.%m.%Y}."
    elif view.unconfirmed:
        view.reason = "Bestätige zuerst alle Einsätze dieses Monats (oben unter „Noch bestätigen“)."
    elif not view.lines:
        view.reason = "In diesem Monat sind keine Stunden bestätigt."
    elif view.missing_rates:
        view.reason = view.missing_text
    view.can_submit = not view.reason
    view.can_withdraw = can_withdraw(view)
    return view


def months_for(person: Person, today: date | None = None) -> list[MonthView]:
    """Offene und eingereichte Monate der Person je Veranstalter, neueste zuerst (bei gleichem Monat der Verein vor den
    Abteilungen nach Namen). Feste Zahl Abfragen."""
    today = today or timezone.localdate()
    club = current_club()
    confirmed = _confirmed(_billable_rows(person))
    unconfirmed = _unconfirmed(_billable_rows(person))
    claims = list(
        Claim.objects.filter(person=person)
        .select_related("department", "person")
        .prefetch_related("lines__participation", "lines__rate_ref")
    )
    function_ids = {row.function_id for row in confirmed if row.function_id}
    latest = max((timezone.localdate(row.occurrence.starts_at) for row in confirmed), default=today)
    found = rates_for([person.pk], function_ids, latest) if function_ids else {}

    views: dict[tuple[int | None, date], MonthView] = {}

    def view_for(department: Department | None, month: date) -> MonthView:
        key = (department.pk if department else None, month)
        if key not in views:
            views[key] = MonthView(person=person, department=department, month=month, deadline=deadline(month, club))
        return views[key]

    for claim in claims:
        view_for(claim.department, claim.month).claim = claim
    for row in confirmed:
        view = view_for(row.occurrence.event.department, month_of(row.occurrence))
        if view.is_open:
            view.lines.append(_computed_line(row, found))
    for row in unconfirmed:
        view = view_for(row.occurrence.event.department, month_of(row.occurrence))
        if view.is_open:
            view.unconfirmed.append(row)
    for view in views.values():
        if not view.is_open and view.claim is not None:
            view.lines = [_snapshot_line(line) for line in view.claim.lines.all()]
        _fill(view, today)
    return sorted(
        views.values(),
        key=lambda item: (
            -item.month.toordinal(),
            item.department is not None,
            item.department.name if item.department else "",
        ),
    )


def month_view(person: Person, department: Department | None, month: date, today: date | None = None) -> MonthView:
    """Ein Monat der Person bei einem Veranstalter (für ``submit``)."""
    today = today or timezone.localdate()
    claim = (
        Claim.objects.filter(person=person, department=department, month=month)
        .prefetch_related("lines__participation", "lines__rate_ref")
        .first()
    )
    view = MonthView(person=person, department=department, month=month, claim=claim, deadline=deadline(month))
    if view.is_open:
        rows = _confirmed(_in_month(_billable_rows(person), department, month))
        function_ids = {row.function_id for row in rows if row.function_id}
        found = rates_for([person.pk], function_ids, add_months(month, 1)) if function_ids else {}
        view.lines = [_computed_line(row, found) for row in rows]
        view.unconfirmed = _unconfirmed(_in_month(_billable_rows(person), department, month))
    elif claim is not None:
        view.lines = [_snapshot_line(line) for line in claim.lines.all()]
    return _fill(view, today)


def open_organizers(month: date) -> list[tuple[Person, list[Department | None]]]:
    """Personen mit bestätigten, noch nicht eingereichten Stunden im Monat, je mit ihren Veranstaltern (der Verein vor
    den Abteilungen nach Namen); zurückgegebene Abrechnungen zählen als offen. Für die Erinnerungen, feste Zahl
    Abfragen."""
    rows = Participation.objects.filter(
        function__is_billable=True,
        status=REGISTERED,
        confirmed_at__isnull=False,
        occurrence__starts_at__gte=_start(month),
        occurrence__starts_at__lt=_start(add_months(month, 1)),
    ).values_list("person_id", "occurrence__event__department_id")
    pending = set(rows) - set(
        Claim.objects.filter(month=month, status__in=LOCKING_STATUSES).values_list("person_id", "department_id")
    )
    persons = Person.objects.in_bulk({person_id for person_id, _ in pending})
    departments = Department.objects.in_bulk({department_id for _, department_id in pending if department_id})
    found: dict[int, list[Department | None]] = {}
    for person_id, department_id in pending:
        found.setdefault(person_id, []).append(departments[department_id] if department_id else None)
    for organizers_of in found.values():
        organizers_of.sort(key=lambda item: (item is not None, item.name if item else ""))
    return [(persons[person_id], found[person_id]) for person_id in sorted(found)]


def open_months(
    person_ids: Collection[int], today: date | None = None, *, submittable: bool = False
) -> dict[int, list[tuple[int | None, date]]]:
    """Je Person die abgeschlossenen Monate (vor dem laufenden) mit bestätigten, noch nicht eingereichten Stunden, je
    als (ID des Veranstalters, Monat), ältester zuerst; zurückgegebene Abrechnungen zählen als offen (wie
    ``open_organizers``). ``submittable``: nur Monate, die sich heute einreichen lassen (wie ``MonthView.can_submit``:
    kein unbestätigter vergangener Einsatz im Monat, Satz für jede Zeile). Für „Zu tun“, höchstens vier Abfragen
    unabhängig von der Zahl der Personen."""
    if not person_ids:
        return {}
    current = (today or timezone.localdate()).replace(day=1)
    rows = Participation.objects.filter(
        person_id__in=person_ids,
        function__is_billable=True,
        status=REGISTERED,
        confirmed_at__isnull=False,
        occurrence__starts_at__lt=_start(current),
    ).values_list("person_id", "occurrence__event__department_id", "occurrence__starts_at", "function_id")
    lines: list[tuple[int, int | None, date, int]] = [
        (person, department, timezone.localdate(starts), function) for person, department, starts, function in rows
    ]
    pending = {(person, department, day.replace(day=1)) for person, department, day, _ in lines}
    if not pending:
        return {}
    claimed = set(
        Claim.objects.filter(person_id__in=person_ids, status__in=LOCKING_STATUSES).values_list(
            "person_id", "department_id", "month"
        )
    )
    pending -= claimed
    if submittable and pending:
        pending -= _blocked_months(person_ids, current, lines)
    found: dict[int, list[tuple[int | None, date]]] = {}
    for person, department, month in sorted(pending, key=lambda row: (row[2], row[1] or 0)):
        found.setdefault(person, []).append((department, month))
    return found


def _blocked_months(
    person_ids: Collection[int], current: date, lines: list[tuple[int, int | None, date, int]]
) -> set[tuple[int, int | None, date]]:
    """(Person, Veranstalter, Monat), die sich nicht einreichen lassen: mit unbestätigtem vergangenem Einsatz (wie
    ``_unconfirmed``) oder mit einer bestätigten Zeile ohne Satz am Termintag. Zwei Abfragen."""
    unconfirmed = Participation.objects.filter(
        person_id__in=person_ids,
        function__is_billable=True,
        status=REGISTERED,
        confirmed_at__isnull=True,
        occurrence__cancelled_at__isnull=True,
        occurrence__starts_at__lte=timezone.now(),
        occurrence__starts_at__lt=_start(current),
    ).values_list("person_id", "occurrence__event__department_id", "occurrence__starts_at")
    blocked: set[tuple[int, int | None, date]] = {
        (person, department, timezone.localdate(starts).replace(day=1)) for person, department, starts in unconfirmed
    }
    found = rates_for(person_ids, {function for *_, function in lines}, max(day for _, _, day, _ in lines))
    for person, department, day, function in lines:
        if not any(rate.valid_from <= day for rate in found.get((person, function), [])):
            blocked.add((person, department, day.replace(day=1)))
    return blocked


# Einreichen


def _notices() -> Any:
    """``notices`` baut auf den Services auf (Monate, Frist); der Import erst beim Aufruf vermeidet den Ringimport."""
    from . import notices

    return notices


def _submit_text(claim: Claim) -> str:
    representative = " (als Vertreter)" if claim.submitted_as == SubmittedAs.REPRESENTATIVE else ""
    late = ", verspätet" if claim.is_late else ""
    return (
        f"Abrechnung von {claim.person} für {claim.month:%m/%Y} ({_organizer_text(claim.department)}) "
        f"eingereicht{representative}{late}"
    )


def _unchanged(lines: list[MonthLine]) -> bool:
    """Stimmen die Zeilen noch mit der Datenbank überein (angemeldet, bestätigt, abrechnungsrelevant, gleiche
    Minuten)? Schutz gegen eine Änderung zwischen Berechnen und Schreiben."""
    expected = {line.participation.pk: line.minutes for line in lines if line.participation is not None}
    current = Participation.objects.filter(
        pk__in=list(expected), status=REGISTERED, confirmed_at__isnull=False, function__is_billable=True
    ).values_list("pk", "minutes")
    return len(expected) == len(lines) and dict(current) == expected


def submit(person: Person, department: Department | None, month: date, by: Any, today: date | None = None) -> Claim:
    """Monat der Person beim Veranstalter einreichen: durch die Person selbst oder ihren Vertreter
    (``rights.can_submit``, sonst ``PermissionDenied``), ab dem Ersten des Folgemonats, mit mindestens einer
    bestätigten Zeile, Satz für jede Zeile und ohne unbestätigte vergangene Einsätze (sonst ``BillingError``).
    Eine zurückgegebene Abrechnung bekommt neue Zeilen und Summen; „verspätet“ entsteht nur beim ersten Einreichen.
    Berechnen und Schreiben laufen in einer kurzen Transaktion; danach werden die Zeilen noch einmal geprüft."""
    if not rights.can_submit(by, person):
        raise PermissionDenied
    today = today or timezone.localdate()
    month = month.replace(day=1)
    own = people_rights.person_of(by)
    try:
        with transaction.atomic():
            view = month_view(person, department, month, today)
            if not view.is_open:
                raise BillingError(ALREADY)
            if not view.can_submit:
                raise BillingError(view.reason)
            fields: dict[str, Any] = {
                "status": ClaimStatus.SUBMITTED,
                "submitted_at": timezone.now(),
                "submitted_by": by if getattr(by, "pk", None) else None,
                "submitted_by_name": str(getattr(by, "display_name", "") or "")[:200],
                "submitted_as": SubmittedAs.SELF
                if own is not None and own.pk == person.pk
                else SubmittedAs.REPRESENTATIVE,
                "total_minutes": view.total_minutes,
                "total_amount": view.total_amount,
            }
            if view.claim is None:
                due = view.deadline
                claim = Claim.objects.create(
                    person=person,
                    department=department,
                    month=month,
                    is_late=due is not None and today > due,
                    **fields,
                )
            else:
                # Nur, wenn sie noch zurückgegeben ist: zwei gleichzeitige Versuche ergeben genau ein Einreichen.
                if not Claim.objects.filter(pk=view.claim.pk, status=ClaimStatus.RETURNED).update(**fields):
                    raise BillingError(ALREADY)
                claim = Claim.objects.get(pk=view.claim.pk)
                claim.lines.all().delete()
            if not _unchanged(view.lines):
                raise BillingError(CHANGED)
            ClaimLine.objects.bulk_create(
                ClaimLine(
                    claim=claim,
                    participation=line.participation,
                    rate_ref=line.rate_ref,
                    starts_at=line.starts_at,
                    ends_at=line.ends_at,
                    event_title=line.event_title[:200],
                    function_name=line.function_name[:100],
                    minutes=line.minutes,
                    rate=cast(Decimal, line.rate),  # ``can_submit``: jede Zeile hat einen Satz
                    amount=cast(Decimal, line.amount),
                )
                for line in view.lines
            )
            audit.log(Area.BILLING, "claim_submit", _submit_text(claim), actor=by, person_id=person.pk)
            _notices().claim_submitted(claim)
    except IntegrityError:
        raise BillingError(ALREADY) from None
    return claim


# Freigeben und Zurückgeben

NOT_SUBMITTED = "Die Abrechnung ist nicht mehr eingereicht. Lade die Seite neu."
NOT_DECIDABLE = "Die Abrechnung ist weder eingereicht noch freigegeben. Lade die Seite neu."
FEEDBACK_REQUIRED = "Gib eine Rückmeldung an, damit klar ist, was zu ändern ist."


def _claim_text(claim: Claim) -> str:
    return f"Abrechnung von {claim.person} für {claim.month:%m/%Y} ({_organizer_text(claim.department)})"


def _decision(by: Any) -> dict[str, Any]:
    return {
        "decided_at": timezone.now(),
        "decided_by": by if getattr(by, "pk", None) else None,
        "decided_by_name": str(getattr(by, "display_name", "") or "")[:200],
    }


def _apply(claim: Claim, fields: dict[str, Any]) -> None:
    for name, value in fields.items():
        setattr(claim, name, value)


def approve(claim: Claim, by: Any) -> None:
    """Eingereichte Abrechnung freigeben: nur mit ``people.rights.can_approve`` (sonst ``PermissionDenied``), nur
    solange sie eingereicht ist (sonst ``BillingError``). Eigene oder vertretene Person: Vermerk „eigene Freigabe“."""
    if not people_rights.can_approve(by, claim.department, claim.person):
        raise PermissionDenied
    fields = {
        "status": ClaimStatus.APPROVED,
        "self_approved": people_rights.is_self_approval(by, claim.person),
        **_decision(by),
    }
    with transaction.atomic():
        # Nur, wenn sie noch eingereicht ist: zwei gleichzeitige Entscheidungen ergeben genau eine.
        if not Claim.objects.filter(pk=claim.pk, status=ClaimStatus.SUBMITTED).update(**fields):
            raise BillingError(NOT_SUBMITTED)
        _apply(claim, fields)
        notes = []
        if claim.corrected_from:
            notes.append(f"korrigierte Abrechnung, ersetzt die Freigabe vom {claim.corrected_from:%d.%m.%Y}")
        if claim.self_approved:
            notes.append("eigene Freigabe")
        text = f"{_claim_text(claim)} freigegeben" + "".join(f" ({note})" for note in notes)
        audit.log(Area.BILLING, "claim_approve", text, actor=by, person_id=claim.person_id)
        _notices().claim_decided(claim)


def send_back(claim: Claim, by: Any, feedback: str) -> None:
    """Abrechnung mit Rückmeldung (Pflicht) zurückgeben; danach ist der Monat wieder offen. Auch freigegebene
    (Korrektur): ``corrected_from`` wird das Datum der ersetzten Freigabe. Rechte wie ``approve``."""
    if not people_rights.can_approve(by, claim.department, claim.person):
        raise PermissionDenied
    feedback = (feedback or "").strip()
    if not feedback:
        raise BillingError(FEEDBACK_REQUIRED)
    with transaction.atomic():
        current = Claim.objects.select_for_update().filter(pk=claim.pk).first()
        if current is None or current.status not in LOCKING_STATUSES:
            raise BillingError(NOT_DECIDABLE)
        reopened = current.status == ClaimStatus.APPROVED
        fields: dict[str, Any] = {
            "status": ClaimStatus.RETURNED,
            "self_approved": False,
            "feedback": feedback,
            **_decision(by),
        }
        if reopened and current.decided_at is not None:
            fields["corrected_from"] = timezone.localdate(current.decided_at)
        if not Claim.objects.filter(pk=claim.pk, status=current.status).update(**fields):
            raise BillingError(NOT_DECIDABLE)
        # Der Monat ist wieder offen: Die Zeilen behalten ihren Schnappschuss, schützen die Teilnahmen aber nicht mehr
        # (Ruling R17); erneutes Einreichen ersetzt sie.
        ClaimLine.objects.filter(claim_id=claim.pk).update(participation=None)
        _apply(claim, fields)
        _notices().claim_decided(claim)
        if reopened:
            replaced = f", ersetzt die Freigabe vom {claim.corrected_from:%d.%m.%Y}" if claim.corrected_from else ""
            audit.log(
                Area.BILLING,
                "claim_reopen",
                f"{_claim_text(claim)} nach Freigabe zur Korrektur zurückgegeben{replaced} (mit Rückmeldung)",
                actor=by,
                person_id=claim.person_id,
            )
        else:
            audit.log(
                Area.BILLING,
                "claim_return",
                f"{_claim_text(claim)} zurückgegeben (mit Rückmeldung)",
                actor=by,
                person_id=claim.person_id,
            )


NOT_RETURNED = "Zurückziehen geht nur bei einer zurückgegebenen Abrechnung."
STILL_CONFIRMED = (
    "In diesem Monat gibt es noch bestätigte Stunden. Reiche die Abrechnung erneut ein oder nimm die Bestätigungen "
    "zuerst zurück."
)


def can_withdraw(view: MonthView) -> bool:
    """Zurückziehen anbieten: zurückgegebene Abrechnung, für die nichts mehr einzureichen ist (Ruling R15)."""
    return view.claim is not None and view.claim.status == ClaimStatus.RETURNED and not view.lines


def withdraw(claim: Claim, by: Any) -> None:
    """Zurückgegebene Abrechnung zurückziehen, wenn im Monat keine bestätigten Stunden mehr sind (Ruling R15): löscht
    die Abrechnung samt Zeilen; der Monat ist danach wie nie eingereicht. Rechte wie beim Einreichen
    (``rights.can_submit``, sonst ``PermissionDenied``)."""
    if not rights.can_submit(by, claim.person):
        raise PermissionDenied
    with transaction.atomic():
        current = Claim.objects.select_for_update().filter(pk=claim.pk).first()
        if current is None or current.status != ClaimStatus.RETURNED:
            raise BillingError(NOT_RETURNED)
        if _confirmed(_in_month(_billable_rows(claim.person), claim.department, claim.month)):
            raise BillingError(STILL_CONFIRMED)
        text = f"{_claim_text(claim)} zurückgezogen"
        Claim.objects.filter(pk=current.pk, status=ClaimStatus.RETURNED).delete()
        audit.log(Area.BILLING, "claim_withdraw", text, actor=by, person_id=claim.person_id)


def undecidable_count() -> int:
    """Zahl der eingereichten Abrechnungen, die niemand freigeben darf (Warnung unter „Verein“)."""
    claims = list(Claim.objects.filter(status=ClaimStatus.SUBMITTED).only("pk", "person_id", "department_id"))
    if not claims:
        return 0
    found = rights.decider_persons(claims)
    return sum(1 for claim in claims if not found[claim.pk])


def undecidable_warnings() -> list[str]:
    """Warnung für die Seite „Verein“ (``club.services.register_club_warning``)."""
    count = undecidable_count()
    if not count:
        return []
    noun = "eingereichte Abrechnung" if count == 1 else "eingereichte Abrechnungen"
    return [
        f"Für {count} {noun} gibt es niemanden, der freigeben darf. Ernenne einen Vereinsleiter, einen weiteren "
        "Abteilungsleiter oder erlaube dem Abteilungsleiter, eigene Abrechnungen freizugeben."
    ]


def claim_view(claim: Claim) -> MonthView:
    """Eine Abrechnung als Monat mit Übersicht je Funktion und Satz aus dem Schnappschuss (Seite der Abrechnung). Die
    Zeilen am besten mit ``prefetch_related("lines__participation", "lines__rate_ref")`` laden (``claim_queryset``)."""
    view = MonthView(person=claim.person, department=claim.department, month=claim.month, claim=claim)
    view.lines = [_snapshot_line(line) for line in claim.lines.all()]
    view.overview = _overview(view.lines)
    view.total_minutes = claim.total_minutes
    view.total_amount = claim.total_amount
    return view


def claim_queryset() -> Any:
    """Abrechnungen mit allem, was ``claim_view`` braucht: feste Zahl Abfragen unabhängig von der Zahl der Zeilen."""
    return Claim.objects.select_related("person", "department").prefetch_related(
        "lines__participation", "lines__rate_ref"
    )


# Seite „Abrechnungen“


@dataclass
class OrganizerMonth:
    """Ein Monat beim Veranstalter: Zahl der Abrechnungen je Status und Personen mit bestätigten Stunden ohne
    Abrechnung (``open``)."""

    month: date
    submitted: int = 0
    approved: int = 0
    returned: int = 0
    open: int = 0

    @property
    def total(self) -> int:
        return self.submitted + self.approved + self.returned


def organizer_months(department: Department | None) -> list[OrganizerMonth]:
    """Monate des Veranstalters, neueste zuerst. Zwei Abfragen."""
    return [row for _, row in organizers_months([department])]


def organizers_months(departments: Sequence[Department | None]) -> list[tuple[Department | None, OrganizerMonth]]:
    """Monate mehrerer Veranstalter (``None`` für den Verein), neueste zuerst, im selben Monat in der Reihenfolge von
    ``departments``; für die Liste des Vereins mit allen Abteilungen. Zwei Abfragen, unabhängig von der Zahl."""
    order = {(item.pk if item else None): index for index, item in enumerate(departments)}
    by_id = {(item.pk if item else None): item for item in departments}
    ids = [key for key in order if key is not None]
    claims = Claim.objects.filter(department__in=ids)
    participations = Participation.objects.filter(occurrence__event__department__in=ids)
    if None in order:
        claims = Claim.objects.filter(Q(department__in=ids) | Q(department__isnull=True))
        participations = Participation.objects.filter(
            Q(occurrence__event__department__in=ids) | Q(occurrence__event__department__isnull=True)
        )
    rows: dict[tuple[int | None, date], OrganizerMonth] = {}
    claimed: set[tuple[int | None, int, date]] = set()
    counters = {
        ClaimStatus.SUBMITTED: "submitted",
        ClaimStatus.APPROVED: "approved",
        ClaimStatus.RETURNED: "returned",
    }
    for department_id, person_id, month, status in claims.values_list("department_id", "person_id", "month", "status"):
        entry = rows.setdefault((department_id, month), OrganizerMonth(month=month))
        setattr(entry, counters[ClaimStatus(status)], getattr(entry, counters[ClaimStatus(status)]) + 1)
        claimed.add((department_id, person_id, month))
    pending: dict[tuple[int | None, date], set[int]] = {}
    confirmed = participations.filter(
        function__is_billable=True, status=REGISTERED, confirmed_at__isnull=False
    ).values_list("occurrence__event__department_id", "person_id", "occurrence__starts_at")
    for department_id, person_id, starts_at in confirmed:
        month = timezone.localdate(starts_at).replace(day=1)
        if (department_id, person_id, month) not in claimed:
            pending.setdefault((department_id, month), set()).add(person_id)
    for key, persons in pending.items():
        rows.setdefault(key, OrganizerMonth(month=key[1])).open = len(persons)
    ordered = sorted(rows.items(), key=lambda item: (-item[0][1].toordinal(), order[item[0][0]]))
    return [(by_id[department_id], row) for (department_id, _), row in ordered]


# Sperre


def lock_reason(participation: Participation) -> str | None:
    """Sperre für ``events.locks.register_lock``. Gesperrt ist

    - jede Teilnahme mit einer Zeile in einer eingereichten oder freigegebenen Abrechnung (auch wenn die Funktion
      inzwischen nicht mehr abrechnungsrelevant ist) und
    - jede aktive (angemeldete) Teilnahme mit abrechnungsrelevanter Funktion, auch ungespeichert (neue Einteilung),
      deren Person beim Veranstalter für den Monat eine eingereichte oder freigegebene Abrechnung hat.
    """
    if (
        participation.pk is not None
        and ClaimLine.objects.filter(participation_id=participation.pk, claim__status__in=LOCKING_STATUSES).exists()
    ):
        return LOCKED
    if participation.function_id is None or participation.person_id is None or participation.status != REGISTERED:
        return None
    function = participation.function
    if function is None or not function.is_billable:
        return None
    occurrence = participation.occurrence
    department_id = occurrence.event.department_id
    organizer = Q(department__isnull=True) if department_id is None else Q(department_id=department_id)
    locked = Claim.objects.filter(
        organizer, person_id=participation.person_id, month=month_of(occurrence), status__in=LOCKING_STATUSES
    )
    return LOCKED if locked.exists() else None


def lock_reasons(participations: Sequence[Participation]) -> list[str | None]:
    """``lock_reason`` für viele Teilnahmen in zwei Abfragen (``events.locks.register_lock``, ``batch``). Die
    Teilnahmen am besten mit Funktion und ``occurrence__event`` laden."""
    rows = list(participations)
    saved = [row.pk for row in rows if row.pk is not None]
    in_claims = (
        set(
            ClaimLine.objects.filter(participation_id__in=saved, claim__status__in=LOCKING_STATUSES).values_list(
                "participation_id", flat=True
            )
        )
        if saved
        else set()
    )
    candidates: list[tuple[int, int, int | None, date]] = []
    for index, row in enumerate(rows):
        if row.pk in in_claims or row.function_id is None or row.person_id is None or row.status != REGISTERED:
            continue
        function = row.function
        if function is None or not function.is_billable:
            continue
        occurrence = row.occurrence
        candidates.append((index, row.person_id, occurrence.event.department_id, month_of(occurrence)))
    locked: set[tuple[int, int | None, date]] = set()
    if candidates:
        locked = set(
            Claim.objects.filter(
                person_id__in={person_id for _, person_id, _, _ in candidates},
                month__in={month for _, _, _, month in candidates},
                status__in=LOCKING_STATUSES,
            ).values_list("person_id", "department_id", "month")
        )
    result: list[str | None] = [LOCKED if row.pk is not None and row.pk in in_claims else None for row in rows]
    for index, person_id, department_id, month in candidates:
        if (person_id, department_id, month) in locked:
            result[index] = LOCKED
    return result


def participations_referenced(rows: Any) -> bool:
    """Steckt eine der Teilnahmen in einer eingereichten oder freigegebenen Abrechnung
    (``events.services.register_participation_reference``)? Dann lässt sich die Veranstaltung nicht löschen. Zeilen
    zurückgegebener Abrechnungen haben keinen Verweis mehr (``send_back``, Ruling R17)."""
    return ClaimLine.objects.filter(participation__in=rows, claim__status__in=LOCKING_STATUSES).exists()


def bound_persons() -> Any:
    """Personen mit Abrechnung (``events.guests.register_binding``): nie automatisch löschen."""
    return Claim.objects.values("person_id")


# Freibetrag


def year_total(person: Person, year: int) -> Decimal:
    """Summe der eingereichten und freigegebenen Abrechnungen der Person im Kalenderjahr über alle Veranstalter."""
    total = Claim.objects.filter(person=person, month__year=year, status__in=LOCKING_STATUSES).aggregate(
        total=Sum("total_amount")
    )["total"]
    return (total or Decimal("0.00")).quantize(CENT)


def allowance() -> Decimal | None:
    """Freibetrag aus den Vereinseinstellungen, leer = keine Anzeige."""
    club = current_club()
    return club.tax_free_allowance if club is not None else None


# Hinweise beim Einreichen, die andere Apps anmelden (Etappe 4a: fehlende Nachweise); ``billing`` kennt sie nicht.
# Sie verhindern das Einreichen nicht.
SubmitHint = Callable[[Person, "Department | None"], list[str]]
_submit_hints: list[SubmitHint] = []


def register_submit_hint(func: SubmitHint) -> None:
    """Hinweis anmelden (in ``AppConfig.ready``): ``func(person, department)`` liefert, was fehlt (Namen); doppeltes
    Anmelden zählt einmal."""
    if func not in _submit_hints:
        _submit_hints.append(func)


def submit_hints(person: Person, department: Department | None) -> list[str]:
    return [name for func in list(_submit_hints) for name in func(person, department)]


def _add_hints(person: Person, months: list[MonthView]) -> None:
    """Hinweise an die offenen Monate, je Veranstalter nur einmal abgefragt."""
    found: dict[str, list[str]] = {}
    for view in months:
        if view.is_open:
            if view.scope not in found:
                found[view.scope] = submit_hints(person, view.department)
            view.hints = found[view.scope]


# Seite „Meine Abrechnung“


@dataclass
class PersonClaims:
    person: Person
    months: list[MonthView]
    year_total: Decimal | None = None


def my_claims(user: Any, today: date | None = None) -> list[PersonClaims]:
    """Je eigener und vertretener Person mit Einsätzen oder Abrechnungen: Monate (offene mit Hinweisen) und (mit
    Freibetrag) die Jahressumme."""
    today = today or timezone.localdate()
    limit = allowance()
    result = []
    for person in visibility.own_persons(user):
        months = months_for(person, today)
        if not months:
            continue
        _add_hints(person, months)
        total = year_total(person, today.year) if limit is not None else None
        result.append(PersonClaims(person=person, months=months, year_total=total))
    return result


# Auskunft


def export_person(person: Person) -> list[dict[str, Any]]:
    """Abrechnungen der Person für die Auskunft (``events.services.register_export``)."""
    claims = Claim.objects.filter(person=person).select_related("department").prefetch_related("lines")
    result = []
    for claim in claims.order_by("month", "pk"):
        result.append(
            {
                "Monat": f"{claim.month:%Y-%m}",
                "Veranstalter": _organizer_text(claim.department),
                "Status": claim.get_status_display(),
                "Minuten": claim.total_minutes,
                "Betrag": str(claim.total_amount),
                "Eingereicht am": timezone.localtime(claim.submitted_at).isoformat(),
                "Eingereicht von": claim.submitted_by_name,
                "Eingereicht als": claim.get_submitted_as_display(),
                "Verspätet": claim.is_late,
                "Entschieden am": timezone.localtime(claim.decided_at).isoformat() if claim.decided_at else None,
                "Entschieden von": claim.decided_by_name,
                "Eigene Freigabe": claim.self_approved,
                "Ersetzt die Freigabe vom": claim.corrected_from.isoformat() if claim.corrected_from else None,
                "Rückmeldung": claim.feedback,
                "Zeilen": [
                    {
                        "Beginn": timezone.localtime(line.starts_at).isoformat(),
                        "Ende": timezone.localtime(line.ends_at).isoformat(),
                        "Veranstaltung": line.event_title,
                        "Funktion": line.function_name,
                        "Minuten": line.minutes,
                        "Satz": str(line.rate),
                        "Betrag": str(line.amount),
                    }
                    for line in claim.lines.all()
                ],
            }
        )
    return result
