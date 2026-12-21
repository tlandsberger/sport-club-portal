"""Termine aus Zeitplänen erzeugen: Rhythmus, Horizont von 12 Monaten, Neu-Erzeugen nach Änderungen.

Zeiten sind Ortszeit (``Europe/Berlin``), auch über die Zeitumstellung.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import Occurrence, ParticipationStatus, Repeat, Schedule

HORIZON_MONTHS = 12
ONE_DAY = timedelta(days=1)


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


@transaction.atomic
def generate(schedule: Schedule, today: date | None = None) -> int:
    """Fehlende Termine von heute (bzw. „Gültig ab“) bis zum Horizont anlegen; liefert deren Zahl. Heute entsteht
    kein Termin, dessen Beginn schon vorbei ist."""
    today = today or timezone.localdate()
    end = horizon(today)
    start = max(schedule.valid_from, today)
    stored = Schedule.objects.filter(pk=schedule.pk).values_list("generated_until", flat=True).get()
    if stored:
        start = max(start, stored + ONE_DAY)
    existing = set(schedule.occurrences.filter(scheduled_on__gte=start).values_list("scheduled_on", flat=True))
    now = timezone.now()
    current_day = timezone.localdate()
    new = []
    for day in schedule_dates(schedule, start, end):
        if day in existing:
            continue
        starts_at = local_datetime(day, schedule.start_time)
        if day == current_day and starts_at <= now:
            continue
        new.append(
            Occurrence(
                event_id=schedule.event_id,
                schedule=schedule,
                scheduled_on=day,
                starts_at=starts_at,
                ends_at=local_datetime(day, schedule.end_time),
                registration_opens_at=hours_before(starts_at, schedule.opens_hours_before),
                registration_closes_at=hours_before(starts_at, schedule.closes_hours_before),
            )
        )
    Occurrence.objects.bulk_create(new)
    schedule.generated_until = max(end, stored) if stored else end
    Schedule.objects.filter(pk=schedule.pk).update(generated_until=schedule.generated_until)
    return len(new)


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
    abgemeldet sind; spätere Module (bestätigte Stunden) ergänzen hier ihre Bedingungen."""
    return (
        occurrence.is_cancelled
        or occurrence.is_modified
        or occurrence.trainers_count is not None
        or occurrence.custom_target_groups
        or occurrence.participations.exclude(status=ParticipationStatus.CANCELLED).exists()
    )


@transaction.atomic
def remove_untouched(schedule: Schedule) -> list[Occurrence]:
    """Zukünftige, unberührte Termine des Zeitplans löschen; liefert die zukünftigen, die bleiben."""
    kept, obsolete = [], []
    for occurrence in schedule.occurrences.filter(starts_at__gt=timezone.now()).select_related("event"):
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
