"""Volljährigkeit (Spec 5.5): Die Vertretung endet mit dem 18. Geburtstag.

- ``announce``: einen Monat vorher (gleicher Kalendertag, sonst Monatsletzter) eine Nachricht an jeden Vertreter mit
  aktivem Benutzer, einmal je Kind, Jahr und Vertreter; ausgefallene Tage werden bis zu ``CATCH_UP_DAYS`` nachgeholt.
  Eigener Job (``register_periodic``), ohne ``today`` nur zwischen 9 und 20 Uhr Ortszeit, damit nachts nichts kommt.
  Nicht über ``notify_person`` der vertretenen Person: Die ginge an deren eigenen Benutzer statt an die Vertreter.
- ``end_representations``: am 18. Geburtstag (Ortszeit) alle Vertretungen der Person lösen, ohne Fenster, damit ein
  ausgefallener Lauf nachgeholt wird. Ohne Geburtsdatum endet nichts.

Wann jemand volljährig ist, entscheidet ``people.services.is_adult`` (wer am 29.02. geboren ist, in Nicht-Schaltjahren
am 01.03.). Das Lösen läuft im nächtlichen Tagesjob (``jobs.daily``).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

from portal.accounts.services import user_of
from portal.club import branding
from portal.compliance.retention import add_months
from portal.notifications import services as notifications
from portal.notifications.models import SentNotification
from portal.people import services as people
from portal.people.models import Person, Representation

logger = logging.getLogger(__name__)

KIND = "privacy"
ADULT_MONTHS = people.ADULT_AGE * 12
NOTICE_MONTHS = 1
CATCH_UP_DAYS = 7
FIRST_HOUR, END_HOUR = 9, 20


def majority_on(born: date) -> date:
    """Erster Tag, an dem ``is_adult`` gilt."""
    year = born.year + people.ADULT_AGE
    try:
        return born.replace(year=year)
    except ValueError:  # 29.02. in einem Nicht-Schaltjahr
        return date(year, 3, 1)


def announce(today: date | None = None) -> int:
    """Vorankündigung an die Vertreter; liefert die Zahl der neuen Benachrichtigungen. Ohne ``today`` (Zeitplaner)
    nur zwischen 9 und 20 Uhr Ortszeit."""
    if today is None:
        local = timezone.localtime()
        if not FIRST_HOUR <= local.hour < END_HOUR:
            return 0
        today = local.date()
    adult_born_by = add_months(today, -ADULT_MONTHS)
    # Grob vorgefiltert (noch minderjährig, Geburtstag in höchstens zwei Monaten), genau wird unten gerechnet.
    representations = Representation.objects.filter(
        represented__birth_date__gt=adult_born_by,
        represented__birth_date__lte=add_months(today, 2 - ADULT_MONTHS),
    ).select_related("represented", "representative__user")
    # Der Zeitplaner ruft alle paar Minuten: Verschicktes vorab laden.
    done = set(SentNotification.objects.filter(key__startswith="privacy-majority-").values_list("key", flat=True))
    sent = 0
    prefix = ""
    for rep in representations:
        child, born = rep.represented, rep.represented.birth_date
        if born is None:
            continue
        birthday = majority_on(born)
        notice_on = add_months(birthday, -NOTICE_MONTHS)
        if not notice_on <= today <= notice_on + timedelta(days=CATCH_UP_DAYS) or today >= birthday:
            continue
        user = getattr(rep.representative, "user", None)
        if user is None:
            continue
        key = f"privacy-majority-{child.pk}-{birthday.year}:{user.pk}"
        if key in done:
            continue
        prefix = prefix or branding.effective(None).name
        sent += notifications.notify(
            user,
            key=key,
            kind=KIND,
            title=f"{_name(child)} wird bald volljährig",
            body=_body(child, birthday),
            url=f"{reverse('people:my_data')}?person={child.pk}",
            mail_prefix=prefix,
        )
    return sent


def announce_job() -> None:
    """Für den Zeitplaner (``register_periodic``)."""
    announce()


def _name(person: Person) -> str:
    return person.first_name or person.display_name


def _body(child: Person, birthday: date) -> str:
    name = _name(child)
    text = f"{name} wird am {birthday:%d.%m.} volljährig. Danach kannst du nicht mehr für {name} handeln."
    if user_of(child) is None:
        departments = [f"die Abteilung {d.name}" for d in people.person_departments(child) if d.is_active]
        inviter = " oder ".join(sorted(departments)) or "den Verein"
        text += f" {name} kann einen eigenen Zugang bekommen; frag dafür {inviter}."
    return text


def end_representations(today: date) -> int:
    """Vertretungen Volljähriger lösen (protokolliert); liefert die Zahl der gelösten. Ein Fehler bei einer Vertretung
    bricht den Lauf nicht ab (der nächste Lauf versucht es erneut)."""
    representations = Representation.objects.filter(
        represented__birth_date__lte=add_months(today, -ADULT_MONTHS)
    ).select_related("represented", "representative")
    ended = 0
    for rep in representations:
        if not people.is_adult(rep.represented, today):
            continue
        try:
            people.unlink_representative(rep, by=None, how="automatisch: volljährig")
        except Exception:
            logger.exception("Vertretung %s konnte nicht gelöst werden", rep.pk)
        else:
            ended += 1
    return ended
