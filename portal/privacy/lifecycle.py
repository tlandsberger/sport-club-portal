"""Grund für die Speicherung (Spec 5.1) und Vormerkung zur Löschung (Spec 5.2).

Eine Person ist **getragen**, solange mindestens eines gilt: Vereinsmitgliedschaft ohne Austritt oder mit Austritt
heute bzw. in der Zukunft; ein Abteilungszeitraum ohne Ende oder mit Ende heute bzw. in der Zukunft; eine Rolle (auch
Gast); sie ist Vertreter einer getragenen, nicht volljährigen Person; sie ist in einem Zeitplan fest eingeteilt, der
nicht abgelaufen ist (``valid_until`` leer oder ab heute). Ein Benutzer allein, Antworten aus ``compliance``,
Abrechnungen, Sätze, Teilnahmen, Favoriten, Abos und Bestellungen tragen nicht (offene Bestellungen und Abrechnungen
sperren nur die Löschung, ``holds``). In der Oberfläche heißt das „Grund für die Speicherung“.

Der Tagesjob (``refresh``) merkt nicht getragene Personen zur Löschung vor (``DeletionSchedule``): Löschdatum ist der
Wegfall + 3 Monate, frühestens der Tag der Nachricht + 1 Monat. Trägt wieder etwas, verschwindet die Vormerkung.
Liegt ein eingetragenes Ende (z. B. der Austritt) später als der festgehaltene Wegfall, beginnt die Frist neu. Die
Nachricht geht direkt per Mail nach dem Commit, einmal je Vormerkung. Verschickt gilt sie erst, wenn das Mail-Backend
mindestens eine Mail angenommen hat; sonst holt jeder Lauf sie nach und schiebt das Löschdatum auf
frühestens den Versandtag + 1 Monat. Bis dahin löscht ``deletion.run`` nicht. Ohne Empfänger gibt es keine Nachricht.

Tag des Wegfalls: das späteste eingetragene Ende (Austritt, Abteilungszeitraum, „gültig bis“ eines Zeitplans). Gründe
ohne eigenes Enddatum (Rolle, Vertretung, laufender Zeitplan) hält jeder Lauf als ``UndatedCarry`` fest; fallen sie
weg, liegt der Wegfall nicht vor dem letzten festgehaltenen Tag. So gilt nach entzogener Rolle oder
gelöster Vertretung die volle Frist, ein rückwirkend eingetragener Austritt zählt aber mit seinem Datum.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.accounts.services import greeting
from portal.compliance.retention import add_months
from portal.core import audit
from portal.core.models import Area
from portal.events.models import ScheduleTrainer
from portal.people import services as people
from portal.people.models import ClubMembership, DepartmentMembership, Person, Representation, RoleAssignment

from . import mail
from .models import DeletionSchedule, UndatedCarry

logger = logging.getLogger(__name__)

KEEP_MONTHS = 3
NOTICE_MONTHS = 1
ADULT_MONTHS = people.ADULT_AGE * 12


def _ongoing(today: date) -> Q:
    return Q(left_on__isnull=True) | Q(left_on__gte=today)


def _own_q(today: date) -> Q:
    """Eigene Gründe ohne Vertretung: Mitgliedschaft, Abteilungszeitraum, Rolle, laufender Zeitplan."""
    return (
        Q(pk__in=ClubMembership.objects.filter(_ongoing(today)).values("person_id"))
        | Q(pk__in=DepartmentMembership.objects.filter(_ongoing(today)).values("person_id"))
        | Q(pk__in=RoleAssignment.objects.values("person_id"))
        | _running_schedule_q(today)
    )


def _running_schedule_q(today: date) -> Q:
    return Q(
        pk__in=ScheduleTrainer.objects.filter(
            Q(schedule__valid_until__isnull=True) | Q(schedule__valid_until__gte=today)
        ).values("person_id")
    )


def _representative_q(today: date) -> Q:
    """Vertreter einer getragenen, nicht volljährigen Person; die vertretene Person ohne weitere Stufe."""
    # Volljährig ist, wer am oder vor diesem Tag geboren ist (wie ``people.services.is_adult``).
    adult_born_by = add_months(today, -ADULT_MONTHS)
    minors = Representation.objects.filter(
        Q(represented__birth_date__isnull=True) | Q(represented__birth_date__gt=adult_born_by),
        represented_id__in=Person.objects.filter(_own_q(today)).values("pk"),
    )
    return Q(pk__in=minors.values("representative_id"))


def _carried_q(today: date) -> Q:
    """Bedingung „getragen“ für ``Person``."""
    return _own_q(today) | _representative_q(today)


def _undated_q(today: date) -> Q:
    """Getragen durch einen Grund ohne eigenes Enddatum: Rolle (auch Gast), Vertretung, laufender Zeitplan."""
    return Q(pk__in=RoleAssignment.objects.values("person_id")) | _running_schedule_q(today) | _representative_q(today)


def carried_ids(person_ids: Iterable[int] | None, today: date) -> set[int]:
    """IDs der getragenen Personen (unter ``person_ids`` bzw. aller); eine Abfrage."""
    persons = Person.objects.filter(_carried_q(today))
    if person_ids is not None:
        persons = persons.filter(pk__in=list(person_ids))
    return set(persons.values_list("pk", flat=True))


def _known_ends(person_ids: Iterable[int], today: date) -> dict[int, date]:
    """Tag des Wegfalls je Person (ohne Eintrag: keiner bekannt): spätestes eingetragenes Ende bis heute
    (Vereinsaustritt, Ende eines Abteilungszeitraums, „gültig bis“ eines Zeitplans mit fester Einteilung), aber nicht
    vor dem letzten Tag, an dem ein Grund ohne Enddatum trug (``UndatedCarry``). Feste Zahl Abfragen."""
    ids = list(person_ids)
    ends: dict[int, date] = {}

    def add(person_id: int, day: date | None) -> None:
        if day is not None and day <= today and (person_id not in ends or day > ends[person_id]):
            ends[person_id] = day

    for person_id, day in ClubMembership.objects.filter(person_id__in=ids).values_list("person_id", "left_on"):
        add(person_id, day)
    for person_id, day in DepartmentMembership.objects.filter(person_id__in=ids).values_list("person_id", "left_on"):
        add(person_id, day)
    for person_id, day in ScheduleTrainer.objects.filter(person_id__in=ids).values_list(
        "person_id", "schedule__valid_until"
    ):
        add(person_id, day)
    for person_id, day in UndatedCarry.objects.filter(person_id__in=ids).values_list("person_id", "last_on"):
        add(person_id, day)
    return ends


def unbound_since(person: Person, today: date) -> date:
    """Tag des Wegfalls: spätestes eingetragenes Ende (Austritt, Zeitraum, Zeitplan) bzw. der letzte Tag mit einem
    Grund ohne Enddatum, je nachdem, was später liegt; sonst ``today``."""
    return _known_ends([person.pk], today).get(person.pk, today)


def due_date(unbound_since: date, notice_on: date) -> date:
    """Wegfall + 3 Monate (gleicher Kalendertag, sonst Monatsletzter), frühestens Tag der Nachricht + 1 Monat."""
    return max(add_months(unbound_since, KEEP_MONTHS), add_months(notice_on, NOTICE_MONTHS))


def schedule_of(person: Person) -> DeletionSchedule | None:
    return DeletionSchedule.objects.filter(person_id=person.pk).first()


def schedules(person_ids: Iterable[int]) -> dict[int, DeletionSchedule]:
    return {item.person_id: item for item in DeletionSchedule.objects.filter(person_id__in=list(person_ids))}


# Tagesjob


def refresh(today: date | None = None) -> tuple[int, int]:
    """Vormerkungen an den heutigen Stand anpassen; liefert (neu vorgemerkt, aufgehoben). Eine kurze Transaktion je
    geänderter Person; ohne Änderungen eine feste Zahl Abfragen."""
    today = today or timezone.localdate()
    carried = carried_ids(None, today)
    existing = dict(DeletionSchedule.objects.values_list("person_id", "unbound_since"))
    unbound = set(Person.objects.exclude(pk__in=carried).values_list("pk", flat=True))
    ends = _known_ends(unbound, today)
    _record_undated(today)
    marked = removed = 0
    for person_id in sorted(set(existing) - unbound):
        removed += _unschedule(person_id, today)
    scheduled: set[int] = set()
    for person_id in sorted(unbound):
        known = ends.get(person_id)
        if person_id in existing and (known is None or known <= existing[person_id]):
            continue
        scheduled.add(person_id)
        marked += _schedule(person_id, known or today, today)
    _catch_up_notices(scheduled, today)
    return marked, removed


def awaiting_notice() -> QuerySet[DeletionSchedule]:
    """Vormerkungen mit Empfänger (wie ``_recipients``), deren Nachricht noch nicht verschickt ist."""
    person = OuterRef("person")
    return DeletionSchedule.objects.filter(notice_sent_at__isnull=True).filter(
        Exists(User.objects.filter(person=person))
        | Exists(Representation.objects.filter(represented=person, representative__user__is_active=True))
        | ~Q(person__email="")
    )


def _catch_up_notices(skip_person_ids: set[int], today: date) -> None:
    """Offene Nachrichten nachholen, außer für die in diesem Lauf (neu) vorgemerkten Personen: Deren
    Nachricht geht schon nach dem Commit ihrer Vormerkung. Ohne offene Nachricht eine Abfrage."""
    pending = awaiting_notice().exclude(person_id__in=sorted(skip_person_ids)).values_list("pk", flat=True)
    for pk in list(pending):
        try:
            send_notice(pk, today)
        except Exception:
            logger.exception("Nachricht zur Vormerkung %s konnte nicht verschickt werden", pk)


def _record_undated(today: date) -> None:
    """``UndatedCarry.last_on = today`` für alle, die heute ein Grund ohne Enddatum trägt (ein Upsert)."""
    ids = Person.objects.filter(_undated_q(today)).values_list("pk", flat=True)
    UndatedCarry.objects.bulk_create(
        [UndatedCarry(person_id=pk, last_on=today) for pk in ids],
        update_conflicts=True,
        unique_fields=["person"],
        update_fields=["last_on"],
    )


def _unschedule(person_id: int, today: date) -> int:
    with transaction.atomic():
        if not carried_ids([person_id], today):
            return 0
        if not DeletionSchedule.objects.filter(person_id=person_id).delete()[0]:
            return 0
        audit.log(Area.PRIVACY, "deletion_unscheduled", "Vormerkung aufgehoben", actor=None, person_id=person_id)
    return 1


def _schedule(person_id: int, since: date, today: date) -> int:
    with transaction.atomic():
        if not Person.objects.filter(pk=person_id).exists() or carried_ids([person_id], today):
            return 0
        due_on = due_date(since, today)
        schedule, _created = DeletionSchedule.objects.update_or_create(
            person_id=person_id, defaults={"unbound_since": since, "due_on": due_on, "notice_sent_at": None}
        )
        audit.log(
            Area.PRIVACY,
            "deletion_scheduled",
            f"Löschung vorgemerkt zum {due_on:%d.%m.%Y}",
            actor=None,
            person_id=person_id,
        )
        pk = schedule.pk
        transaction.on_commit(lambda: send_notice(pk, today), robust=True)
    return 1


# Nachricht beim Vormerken


def _recipients(person: Person) -> list[tuple[str, Person, bool, bool]]:
    """(Adresse, anzusprechende Person, eigene Daten?, kann sich anmelden?): eigener Benutzer (auch deaktiviert),
    sonst die aktiven Benutzer der Vertreter, sonst die E-Mail-Adresse der Person."""
    own = User.objects.filter(person=person).first()
    if own is not None:
        return [(own.email, person, True, own.is_active)]
    representatives = [(user.email, user.person, False, True) for user in people.recipients(person)]
    if representatives:
        return representatives
    return [(person.email, person, True, False)] if person.email else []


def send_notice(schedule_pk: int, today: date | None = None) -> int:
    """Nachricht zur Vormerkung verschicken; liefert die Zahl der verschickten Mails. Ohne Empfänger keine.

    Außerhalb einer Transaktion aufrufen (nach dem Commit). Hat das Mail-Backend mindestens eine Mail angenommen, hält
    eine eigene kurze Transaktion den Versand fest und schiebt das Löschdatum auf frühestens ``today`` + 1 Monat
    (bei einer nachgeholten Nachricht); verworfene Mails zählen nicht."""
    today = today or timezone.localdate()
    schedule = DeletionSchedule.objects.select_related("person").filter(pk=schedule_pk).first()
    if schedule is None or schedule.notice_sent_at is not None:
        return 0
    person = schedule.person
    due_on = max(schedule.due_on, add_months(today, NOTICE_MONTHS))
    due = f"{due_on:%d.%m.%Y}"
    url = settings.BASE_URL + reverse("people:my_data")
    sent = 0
    for address, addressee, own, can_sign_in in _recipients(person):
        subject = f"Löschung deiner Daten am {due}" if own else f"Löschung der Daten von {person.display_name} am {due}"
        context = {
            "greeting": greeting(addressee),
            "name": person.display_name,
            "own": own,
            "can_sign_in": can_sign_in,
            "due": due,
            "url": url,
        }
        try:
            sent += mail.send(subject, "privacy/email/scheduled", context, address)
        except Exception:
            logger.exception("Nachricht zur Vormerkung %s an einen Empfänger fehlgeschlagen", schedule.pk)
    if sent:
        _record_notice(schedule, due_on)
    return sent


def _record_notice(schedule: DeletionSchedule, due_on: date) -> None:
    """Versand festhalten. Hat sich die Vormerkung inzwischen geändert (neu vorgemerkt), bleibt sie, wie sie ist: Ihre
    eigene Nachricht folgt."""
    with transaction.atomic():
        updated = DeletionSchedule.objects.filter(
            pk=schedule.pk, notice_sent_at__isnull=True, due_on=schedule.due_on
        ).update(notice_sent_at=timezone.now(), due_on=due_on)
        if updated and due_on != schedule.due_on:
            audit.log(
                Area.PRIVACY,
                "deletion_postponed",
                f"Löschung verschoben auf den {due_on:%d.%m.%Y} (Nachricht nachgeholt)",
                actor=None,
                person_id=schedule.person_id,
            )
