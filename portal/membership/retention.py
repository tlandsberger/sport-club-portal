"""Aufräumen der Mitgliedsanträge (Datenschutz), täglich über ``cleanup``:

- Unbestätigte Anträge aus dem öffentlichen Formular werden nach ``CONFIRM_DAYS`` (7) Tagen gelöscht – so verspricht
  es die Mail mit dem Bestätigungslink.
- Abgelehnte Anträge werden ``REJECTED_MONTHS`` (3) Monate nach der Entscheidung gelöscht (Tag der Entscheidung in
  Ortszeit, gleicher Kalendertag).
- Angenommene (auch teilweise) werden auf die Entscheidung reduziert: Die Daten stehen dann bei der Person; es bleiben
  Stand, Person, beantragte Mitgliedschaften mit Entscheidung, Daten, wer gestellt und entschieden hat, die Begründung
  der Ablehnung einzelner Mitgliedschaften und wann das SEPA-Mandat erteilt wurde.
- Der IP-Hash (Begrenzung je Anschluss und Stunde) wird nach ``IP_HASH_DAYS`` (1) Tag geleert.

Jeder Schritt in einer eigenen kurzen Transaktion; protokolliert ohne Namen bzw. mit der Person.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from portal.compliance.retention import add_months
from portal.core import audit
from portal.core.models import Area

from .models import MembershipRequest, RequestStatus
from .services import CONFIRM_DAYS

logger = logging.getLogger(__name__)

REJECTED_MONTHS = 3
IP_HASH_DAYS = 1
REDUCED_FIELDS: dict[str, Any] = {
    "applicant": {},
    "guardian": None,
    "email": "",
    "consents": [],
    "account_holder_encrypted": "",
    "iban_encrypted": "",
    "bic": "",
    "mandate_text": "",
    "ip_hash": "",
    "confirm_token": "",
    "form_key": "",
}


@dataclass(frozen=True)
class Result:
    unconfirmed: int
    rejected: int
    reduced: int
    ip_hashes: int


def _requests_text(count: int, adjective: str) -> str:
    return f"{count} {adjective}r Mitgliedsantrag" if count == 1 else f"{count} {adjective} Mitgliedsanträge"


def delete_unconfirmed(now: datetime) -> int:
    with transaction.atomic():
        rows = MembershipRequest.objects.filter(
            status=RequestStatus.DRAFT,
            confirmed_at__isnull=True,
            created_at__lt=now - timedelta(days=CONFIRM_DAYS),
        )
        count = len(rows.values_list("pk", flat=True))
        if count:
            rows.delete()
            audit.log(
                Area.MEMBERSHIP,
                "request_cleanup_unconfirmed",
                f"{_requests_text(count, 'unbestätigte')} gelöscht "
                f"(nicht innerhalb von {CONFIRM_DAYS} Tagen bestätigt)",
                actor=None,
            )
    return count


def delete_rejected(now: datetime) -> int:
    """Abgelehnt am Tag X: gelöscht ab X + 3 Monate."""
    last_day = add_months(timezone.localdate(now), -REJECTED_MONTHS)
    cut = timezone.make_aware(datetime.combine(last_day + timedelta(days=1), time.min))
    count = 0
    rows = MembershipRequest.objects.filter(status=RequestStatus.REJECTED, decided_at__lt=cut)
    for pk, person_id in list(rows.values_list("pk", "person_id")):
        with transaction.atomic():
            if not MembershipRequest.objects.filter(pk=pk, status=RequestStatus.REJECTED).delete()[0]:
                continue
            audit.log(
                Area.MEMBERSHIP,
                "request_cleanup_rejected",
                f"Abgelehnten Mitgliedsantrag gelöscht ({REJECTED_MONTHS} Monate nach der Entscheidung)",
                actor=None,
                person_id=person_id,
            )
            count += 1
    return count


def reduce_accepted(now: datetime) -> int:
    count = 0
    rows = MembershipRequest.objects.filter(
        status__in=[RequestStatus.ACCEPTED, RequestStatus.PARTLY], decided_at__isnull=False, reduced_at__isnull=True
    )
    for pk, person_id in list(rows.values_list("pk", "person_id")):
        with transaction.atomic():
            if not MembershipRequest.objects.filter(pk=pk, reduced_at__isnull=True).update(
                reduced_at=now, **REDUCED_FIELDS
            ):
                continue
            audit.log(
                Area.MEMBERSHIP,
                "request_reduce",
                "Mitgliedsantrag auf die Entscheidung reduziert (Antrags- und Bankdaten gelöscht)",
                actor=None,
                person_id=person_id,
            )
            count += 1
    return count


def clear_ip_hashes(now: datetime) -> int:
    return (
        MembershipRequest.objects.exclude(ip_hash="")
        .filter(created_at__lt=now - timedelta(days=IP_HASH_DAYS))
        .update(ip_hash="")
    )


def cleanup(now: datetime | None = None) -> Result:
    now = now or timezone.now()
    return Result(
        unconfirmed=delete_unconfirmed(now),
        rejected=delete_rejected(now),
        reduced=reduce_accepted(now),
        ip_hashes=clear_ip_hashes(now),
    )


def daily_job() -> None:
    cleanup()
