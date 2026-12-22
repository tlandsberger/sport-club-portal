"""Termine aus Zeitplänen erzeugen: Rhythmus, Horizont von 12 Monaten, Neu-Erzeugen nach Änderungen.

Zeiten sind Ortszeit (``Europe/Berlin``), auch über die Zeitumstellung.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, time, timedelta

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import (
    INACTIVE_STATUSES,
    ClosurePeriod,
    Occurrence,
    Participation,
    ParticipationStatus,
    Repeat,
    Schedule,
    ScheduleTrainer,
)

HORIZON_MONTHS = 12
ONE_DAY = timedelta(days=1)
# Tage, mit denen sich rechnen lässt (Zeitzone, Nachbartage); Eingaben außerhalb sind Fehler bzw. fallen auf heute.
FIRST_DAY, LAST_DAY = date(1900, 1, 1), date(9998, 12, 31)


def in_range(day: date) -> bool:
    return FIRST_DAY <= day <= LAST_DAY


def horizon(today: date | None = None) -> date:
    """Letzter Tag, an dem Termine liegen dürfen: heute plus 12 Monate."""
    today = today or timezone.localdate()
    year, month = divmod(today.month - 1 + HORIZON_MONTHS, 12)
    try:
        return today.replace(year=today.year + year, month=month + 1)
    except ValueError:  # 29. Februar
        return today.replace(year=today.year + year, month=month + 1, day=28)


def local_datetime(day: date, at: time) -> datetime:
    """Ortszeit am Tag als Zeitpunkt mit Zeitzone."""
    return timezone.make_aware(datetime.combine(day, at))


def hours_before(moment: datetime, hours: int | None) -> datetime | None:
    """Tatsächlich ``hours`` Stunden früher (in UTC gerechnet, auch über die Zeitumstellung)."""
    if hours is None:
        return None
    return timezone.localtime(moment.astimezone(UTC) - timedelta(hours=hours))


def on_schedule(schedule: Schedule, day: date) -> bool:
    """Liegt ``day`` im Zeitplan (Wochentag, Gültigkeit, Rhythmus)?"""
    if day.weekday() != schedule.weekday or day < schedule.valid_from:
        return False
    if schedule.valid_until and day > schedule.valid_until:
        return False
    if schedule.repeat == Repeat.MONTH:
        if schedule.week_of_month == -1:
            return (day + timedelta(weeks=1)).month != day.month
        return (day.day - 1) // 7 + 1 == schedule.week_of_month
    # Takt ab dem ersten passenden Wochentag seit „Gültig ab“, unabhängig vom Zeitpunkt des Erzeugens.
    anchor = schedule.valid_from + timedelta(days=(schedule.weekday - schedule.valid_from.weekday()) % 7)
    return (day - anchor).days // 7 % schedule.interval == 0


def schedule_dates(schedule: Schedule, start: date, end: date) -> Iterator[date]:
    """Alle Tage des Zeitplans von ``start`` bis ``end`` (einschließlich)."""
    day = start + timedelta(days=(schedule.weekday - start.weekday()) % 7)
    while day <= end:
        if on_schedule(schedule, day):
            yield day
        day += timedelta(weeks=1)


def closure_periods(schedule_ids: Iterable[int]) -> dict[int, list[ClosurePeriod]]:
    """Zeiträume je Zeitplan aus den gewählten Einträgen („Fällt aus in“)."""
    rows = Schedule.closures.through.objects.filter(schedule_id__in=list(schedule_ids)).values_list(
        "schedule_id", "closure_id"
    )
    selected: dict[int, set[int]] = {}
    for schedule_id, closure_id in rows:
        selected.setdefault(schedule_id, set()).add(closure_id)
    if not selected:
        return {}
    wanted = set().union(*selected.values())
    periods = list(ClosurePeriod.objects.filter(closure_id__in=wanted).select_related("closure"))
    return {key: [item for item in periods if item.closure_id in ids] for key, ids in selected.items()}


def covering(periods: Iterable[ClosurePeriod], day: date) -> ClosurePeriod | None:
    """Der erste Zeitraum, in dem ``day`` liegt."""
    return next((period for period in periods if period.first <= day <= period.last), None)


@transaction.atomic
def generate(schedule: Schedule, today: date | None = None) -> int:
    """Fehlende Termine von heute (bzw. „Gültig ab“) bis zum Horizont anlegen; liefert deren Zahl. Heute entsteht
    kein Termin, dessen Beginn schon vorbei ist. Fällt ein Termin in Ferien oder auf einen Feiertag, entsteht er
    abgesagt (ohne Haken: Es gibt noch niemanden, der davon wissen muss)."""
    today = today or timezone.localdate()
    end = horizon(today)
    start = max(schedule.valid_from, today)
    stored = Schedule.objects.filter(pk=schedule.pk).values_list("generated_until", flat=True).get()
    if stored:
        start = max(start, stored + ONE_DAY)
    existing = set(schedule.occurrences.filter(scheduled_on__gte=start).values_list("scheduled_on", flat=True))
    now = timezone.now()
    current_day = timezone.localdate()
    periods = closure_periods([schedule.pk]).get(schedule.pk, [])
    new = []
    for day in schedule_dates(schedule, start, end):
        if day in existing:
            continue
        starts_at = local_datetime(day, schedule.start_time)
        if day == current_day and starts_at <= now:
            continue
        closed = covering(periods, day)
        new.append(
            Occurrence(
                event_id=schedule.event_id,
                schedule=schedule,
                scheduled_on=day,
                starts_at=starts_at,
                ends_at=local_datetime(day, schedule.end_time),
                registration_opens_at=hours_before(starts_at, schedule.opens_hours_before),
                registration_closes_at=hours_before(starts_at, schedule.closes_hours_before),
                closure_period=closed,
                cancelled_at=now if closed else None,
                cancel_reason=closed.name if closed else "",
            )
        )
    Occurrence.objects.bulk_create(new)
    _add_trainers(schedule, [on for occurrence in new if (on := occurrence.scheduled_on) is not None])
    schedule.generated_until = max(end, stored) if stored else end
    Schedule.objects.filter(pk=schedule.pk).update(generated_until=schedule.generated_until)
    return len(new)


def _add_trainers(schedule: Schedule, days: list[date]) -> None:
    """Die fest eingeteilten Übungsleiter des Zeitplans mit ihrer Funktion an neuen Terminen eintragen, soweit sie die
    Funktion am Termintag noch übernehmen dürfen (``trainers.schedule_trainers_by_day``). Fällt dadurch an einem
    Termin jeder abrechnungsrelevante weg, bekommt er „Übungsleiter fehlt“, sofern er nicht abgesagt ist (wie
    ``trainers._update_missing``, ohne Nachricht; die Erinnerung vor dem Termin folgt). Protokolliert ist die feste
    Einteilung selbst (``trainers.save_schedule_trainer``)."""
    from . import trainers

    if not days or not schedule.trainers.exists():
        return
    by_day = trainers.schedule_trainers_by_day(schedule, sorted(set(days)))
    created = list(schedule.occurrences.filter(scheduled_on__in=days).values_list("pk", "scheduled_on"))
    rows: list[Participation] = []
    missing: list[int] = []
    for pk, day in created:
        if day is None:  # erzeugte Termine haben immer ``scheduled_on``
            continue
        available, unavailable = by_day[day]
        rows += [
            Participation(occurrence_id=pk, person_id=entry.person_id, function_id=entry.function_id)
            for entry in available
        ]
        lost_billable = any(entry.function.is_billable for entry in unavailable)
        if lost_billable and not any(entry.function.is_billable for entry in available):
            missing.append(pk)
    Participation.objects.bulk_create(rows)
    if missing:
        now = timezone.now()
        Occurrence.objects.filter(pk__in=missing, cancelled_at__isnull=True, starts_at__gt=now).update(
            trainer_missing_since=now
        )


def ensure_generated(today: date | None = None) -> None:
    """Den Horizont nachrollen (beim Aufruf der Terminseiten); deaktivierte Abteilungen erhalten keine Termine."""
    today = today or timezone.localdate()
    due = (
        Schedule.objects.filter(Q(generated_until__isnull=True) | Q(generated_until__lt=horizon(today)))
        .filter(Q(event__department__isnull=True) | Q(event__department__is_active=True))
        .exclude(valid_until__isnull=False, generated_until__gte=F("valid_until"))
    )
    for schedule in due:
        generate(schedule, today)


def is_touched(occurrence: Occurrence) -> bool:
    """Hat der Termin etwas, das beim Neu-Erzeugen nicht verloren gehen darf? Dazu zählen Teilnahmen, die nicht
    abgemeldet sind, ausgetragene Übungsleiter, bestätigte Stunden und „Übungsleiter fehlt“. Die fest eingeteilten
    Übungsleiter des Zeitplans mit ihrer Funktion zählen nicht: Sie entstehen beim Neu-Erzeugen wieder. Eine Absage
    durch Ferien zählt nicht (der Abgleich verwaltet sie), „Findet doch statt“ dagegen schon."""
    if (
        (occurrence.is_cancelled and occurrence.closure_period_id is None)
        or occurrence.closure_exempt
        or occurrence.is_modified
        or occurrence.trainers_count is not None
        or occurrence.custom_target_groups
        or occurrence.trainer_missing_since is not None
    ):
        return True
    rows = occurrence.participations.all()
    if rows.filter(
        Q(confirmed_at__isnull=False) | Q(status=ParticipationStatus.CANCELLED, function__isnull=False)
    ).exists():
        return True
    active = rows.exclude(status__in=INACTIVE_STATUSES)
    if occurrence.schedule_id is not None:
        fixed = Q()
        pairs = ScheduleTrainer.objects.filter(schedule_id=occurrence.schedule_id).values_list(
            "person_id", "function_id"
        )
        for person_id, function_id in pairs:
            fixed |= Q(person_id=person_id, function_id=function_id)
        if fixed:
            active = active.exclude(fixed)
    return active.exists()


@transaction.atomic
def remove_untouched(schedule: Schedule) -> list[Occurrence]:
    """Zukünftige, unberührte Termine des Zeitplans löschen; liefert die zukünftigen, die bleiben."""
    kept, obsolete = [], []
    for occurrence in schedule.occurrences.filter(starts_at__gt=timezone.now()).select_related("event", "schedule"):
        if is_touched(occurrence):
            kept.append(occurrence)
        else:
            obsolete.append(occurrence.pk)
    Occurrence.objects.filter(pk__in=obsolete).delete()
    return kept


@transaction.atomic
def regenerate(schedule: Schedule) -> list[Occurrence]:
    """Nach einer Änderung des Zeitplans: unberührte zukünftige Termine neu erzeugen. Liefert die zukünftigen Termine,
    die sich nicht ersetzen lassen und unverändert bleiben."""
    kept = remove_untouched(schedule)
    Schedule.objects.filter(pk=schedule.pk).update(generated_until=None)
    generate(schedule)
    return kept
