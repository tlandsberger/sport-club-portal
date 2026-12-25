"""Personen löschen (Spec 5.3, 5.4): auf Wunsch (``delete_person``), Vorschau dazu (``preview``) und der tägliche
Lauf für fällige Vormerkungen (``run``).

Gelöscht wird nur hier. Alles, was an der Person hängt, geht über die Fremdschlüssel mit (``CASCADE``), Dateien über
die vorhandenen ``post_delete``-Handler nach dem Commit (bei Abbruch bleiben sie). Abrechnungen werden vorher je
Objekt gelöscht, weil ihre Zeilen die Teilnahmen schützen (``ClaimLine.participation`` ist ``PROTECT``). Das
Änderungsprotokoll über die Person (und über ihren Benutzer) verschwindet; übrig bleibt ein Eintrag „Person gelöscht
(Grund)“ mit der internen Nummer, ohne Namen. Wer einen Benutzer hatte, bekommt nach dem Commit eine Mail mit dem
Grund. Plätze an kommenden Terminen werden von der Warteliste besetzt (``events.registration.promote``), vertretene
Personen bekommen einen Eintrag „Vertretung beendet (Vertreter gelöscht)“. Bestellungen im Shop gehen mit der Person
(samt Positionen und Liefer-Ständen); was sie für andere aufgegeben hat, bleibt (``created_by`` wird leer). Aus der
Mitgliedschaft gehen Anträge zur Person, Austritte, Tarifzuordnungen und SEPA-Mandate mit; dazu Anträge ohne Person mit
einer ihrer E-Mail-Adressen, außer offenen (``membership.services.requests_by_email``). Anträge, die sie nur gestellt
oder entschieden hat, bleiben (``submitted_by``/``decided_by`` werden leer).

Nie gelöscht werden: die eigene Person der handelnden Person, der letzte Vereinsadministrator und Personen mit einer
Löschsperre (``holds``) – weder auf Wunsch noch automatisch.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from allauth.usersessions.models import UserSession
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.db import transaction
from django.db.models import Count, Exists, IntegerField, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from portal.accounts.models import Invitation, User
from portal.accounts.services import greeting, is_last_admin
from portal.billing.models import Claim, HourlyRate
from portal.compliance.models import ConsentRecord, Declaration, Proof
from portal.core import audit
from portal.core.models import Area
from portal.events import registration
from portal.events.models import (
    CalendarFeed,
    EventFavorite,
    GuestProfile,
    Occurrence,
    Participation,
    ParticipationStatus,
    ScheduleTrainer,
)
from portal.membership import services as membership_services
from portal.membership.models import Mandate, MembershipRequest, Resignation, TariffAssignment
from portal.notifications.models import PushNotificationSubscription
from portal.people.models import ClubMembership, DepartmentMembership, Person, Representation, RoleAssignment
from portal.shop.models import Order

from . import holds, lifecycle, mail
from .holds import Hold
from .models import DeletionSchedule

if TYPE_CHECKING:
    from django.db.models import Model

logger = logging.getLogger(__name__)

REASON_EXPIRED = "3 Monate nach Wegfall des Grundes für die Speicherung"
REASON_REQUEST = "auf Wunsch"
REASONS = (REASON_EXPIRED, REASON_REQUEST)

OWN_PERSON_TEXT = "Du kannst deine eigene Person nicht löschen."
LAST_ADMIN_TEXT = "Der letzte Vereinsadministrator kann nicht gelöscht werden."


class DeletionBlocked(Exception):
    """Die Person darf (jetzt) nicht gelöscht werden; der Text sagt warum."""


class AlreadyDeleted(Exception):
    """Die Person ist inzwischen gelöscht (z. B. von einer gleichzeitigen Anfrage)."""


def blocked_reason(person: Person, by: User | None, today: date | None = None) -> str | None:
    """Warum die Person nicht gelöscht werden darf (eigene Person, letzter Vereinsadministrator, Löschsperre), sonst
    ``None``."""
    today = today or timezone.localdate()
    if by is not None and by.person_id == person.pk:
        return OWN_PERSON_TEXT
    if is_last_admin(person):
        return LAST_ADMIN_TEXT
    hold = holds.hold_of(person, today)
    if hold is not None:
        return f"Löschung {hold.text}."
    return None


def delete_person(person: Person, by: User | None, reason: str, *, today: date | None = None) -> None:
    """Person mit allem, was an ihr hängt, in einer Transaktion löschen. ``reason`` ist ``REASON_EXPIRED`` oder
    ``REASON_REQUEST`` (dann mit handelnder Person ``by``). Wirft ``DeletionBlocked`` bei eigener Person, letztem
    Vereinsadministrator oder Löschsperre, ``AlreadyDeleted``, wenn die Person schon gelöscht ist."""
    if reason not in REASONS:
        raise ValueError(f"Unbekannter Grund: {reason}")
    if reason == REASON_REQUEST and by is None:
        raise ValueError("Löschen auf Wunsch braucht eine handelnde Person.")
    today = today or timezone.localdate()
    # Vor der Schreibtransaktion: Dafür wird jede Sitzung einzeln entschlüsselt.
    session_keys = _db_session_keys(person)
    with transaction.atomic():
        found = Person.objects.filter(pk=person.pk).first()
        if found is None:
            raise AlreadyDeleted
        person = found
        blocked = blocked_reason(person, by, today)
        if blocked:
            raise DeletionBlocked(blocked)
        user = User.objects.filter(person=person).first()
        notice = (user.email, greeting(person)) if user is not None else None
        # Kommende Termine, an denen die Person einen Platz belegt: Danach rückt die Warteliste nach.
        freed = list(
            Occurrence.objects.filter(
                participations__person=person,
                participations__status=ParticipationStatus.REGISTERED,
                starts_at__gt=timezone.now(),
                cancelled_at__isnull=True,
            )
            .distinct()
            .order_by("starts_at", "pk")
        )
        represented_ids = list(
            Representation.objects.filter(representative=person).values_list("represented_id", flat=True)
        )
        # Abrechnungen zuerst: Ihre Zeilen schützen die Teilnahmen, die mit der Person verschwinden.
        for claim in Claim.objects.filter(person=person):
            claim.delete()
        # Anträge ohne Person mit einer ihrer E-Mail-Adressen (die zur Person gehen über den Fremdschlüssel mit)
        membership_services.requests_by_email(person).delete()
        person_id = person.pk
        audit.forget_person(person_id)
        if user is not None:
            audit.forget_user(user.pk)
            membership_services.clear_submitter_data(user)
            # Sitzungen des Benutzers gehen mit (auch ein Zwischenstand des Antragsformulars mit Bankdaten).
            for session in UserSession.objects.filter(user=user):
                session.end()
            # Auch Sitzungen ohne allauth-``UserSession``
            Session.objects.filter(pk__in=session_keys).delete()
        person.delete()
        audit.log(Area.PRIVACY, "person_deleted", f"Person gelöscht ({reason})", actor=by, person_id=person_id)
        for represented_id in represented_ids:
            audit.log(
                Area.PRIVACY,
                "representation_end",
                "Vertretung beendet (Vertreter gelöscht)",
                actor=by,
                person_id=represented_id,
            )
        for occurrence in freed:
            # Nachrücken samt Haken (Benachrichtigung) nach dem Commit, wie beim Abmelden.
            registration.promote(occurrence, by)
        if notice is not None:
            address, salutation = notice
            transaction.on_commit(lambda: _send_deleted(address, salutation, reason), robust=True)


def _db_session_keys(person: Person) -> list[str]:
    """Schlüssel aller Datenbank-Sitzungen, die zum Benutzer der Person gehören."""
    user_id = User.objects.filter(person=person).values_list("pk", flat=True).first()
    if user_id is None or settings.SESSION_ENGINE != "django.contrib.sessions.backends.db":
        return []
    return [
        session.pk
        for session in Session.objects.all().iterator()
        if session.get_decoded().get(SESSION_KEY) == str(user_id)
    ]


def _send_deleted(address: str, salutation: str, reason: str) -> None:
    """Mail an den gelöschten Benutzer; ein Fehler beim Versand ändert am Löschen nichts."""
    try:
        mail.send(
            "Deine Daten wurden gelöscht", "privacy/email/deleted", {"greeting": salutation, "reason": reason}, address
        )
    except Exception:
        logger.exception("Mail über das Löschen einer Person konnte nicht verschickt werden")


# Täglicher Lauf


def run(today: date | None = None) -> int:
    """Fällige Vormerkungen (``due_on`` bis heute) ohne Löschsperre löschen; eine Transaktion je Person. Wen wieder
    etwas trägt, der bleibt (die Vormerkung hebt ``lifecycle.refresh`` auf); wer einen Empfänger, aber noch keine
    Nachricht bekommen hat, auch (``lifecycle.awaiting_notice``). Gesperrte Personen und Fehler bei einer
    Person brechen den Lauf nicht ab. Liefert die Zahl der gelöschten Personen."""
    today = today or timezone.localdate()
    person_ids = list(
        DeletionSchedule.objects.filter(due_on__lte=today)
        .exclude(pk__in=lifecycle.awaiting_notice().values("pk"))
        .values_list("person_id", flat=True)
    )
    held = holds.holds(person_ids, today)
    count = 0
    for person_id in person_ids:
        if person_id in held:
            continue
        try:
            if _run_one(person_id, today):
                count += 1
        except DeletionBlocked as error:
            logger.info("Person %s nicht gelöscht: %s", person_id, error)
        except Exception:
            logger.exception("Löschen der Person %s fehlgeschlagen", person_id)
    return count


def _run_one(person_id: int, today: date) -> bool:
    with transaction.atomic():
        person = Person.objects.filter(pk=person_id, deletion_schedule__due_on__lte=today).first()
        if person is None or lifecycle.carried_ids([person_id], today):
            return False
        if lifecycle.awaiting_notice().filter(person_id=person_id).exists():
            return False
        delete_person(person, None, REASON_EXPIRED, today=today)
    return True


# Vorschau für die Bestätigungsseite


@dataclass(frozen=True)
class Preview:
    """Was mit der Person verschwindet (``counts``: Bereich → Zahl, in Anzeigereihenfolge) und wovor zu warnen ist:
    aktive Mitgliedschaft, Rollen, feste Einteilung in laufenden Zeitplänen, vertretene Personen, Löschsperre."""

    has_user: bool
    counts: dict[str, int]
    active_membership: bool
    roles: list[str] = field(default_factory=list)
    schedules: list[str] = field(default_factory=list)
    represented: list[str] = field(default_factory=list)
    hold: Hold | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def has_warnings(self) -> bool:
        return bool(
            self.active_membership or self.roles or self.schedules or self.represented or self.hold or self.warnings
        )


def _count(queryset: QuerySet[Model], outer: str = "person") -> Coalesce:
    rows = queryset.filter(**{outer: OuterRef("pk")}).order_by().values(outer).annotate(total=Count("pk"))
    return Coalesce(Subquery(rows.values("total"), output_field=IntegerField()), 0)


COUNTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Mitgliedschaften", ("n_club_memberships", "n_department_memberships")),
    ("Rollen", ("n_roles",)),
    ("Vertretungen", ("n_representing", "n_represented_by")),
    ("Einladungen", ("n_invitations",)),
    ("Teilnahmen", ("n_participations",)),
    ("Favoriten", ("n_favorites",)),
    ("Kalender-Abos", ("n_feeds",)),
    ("Gastdaten", ("n_guest",)),
    ("Abrechnungen", ("n_claims",)),
    ("Stundensätze", ("n_rates",)),
    ("Erklärungen", ("n_declarations",)),
    ("Nachweise", ("n_proofs",)),
    ("Einwilligungen", ("n_consents",)),
    ("Bestellungen", ("n_orders",)),
    ("Mitgliedsanträge", ("n_requests",)),
    ("Austritte", ("n_resignations",)),
    ("Tarifzuordnungen", ("n_tariffs",)),
    ("SEPA-Mandate", ("n_mandates",)),
    ("Geräte für Push-Benachrichtigungen", ("n_push",)),
)


def preview(person: Person, *, today: date | None = None) -> Preview:
    """Zählungen und Warnungen für die Bestätigungsseite; feste Zahl Abfragen."""
    today = today or timezone.localdate()
    ongoing = Q(left_on__isnull=True) | Q(left_on__gte=today)
    row: Mapping[str, Any] = (
        Person.objects.filter(pk=person.pk)
        .annotate(
            has_user=Exists(User.objects.filter(person=OuterRef("pk"))),
            active_club=Exists(ClubMembership.objects.filter(ongoing, person=OuterRef("pk"))),
            active_department=Exists(DepartmentMembership.objects.filter(ongoing, person=OuterRef("pk"))),
            n_club_memberships=_count(ClubMembership.objects.all()),
            n_department_memberships=_count(DepartmentMembership.objects.all()),
            n_roles=_count(RoleAssignment.objects.all()),
            n_representing=_count(Representation.objects.all(), "representative"),
            n_represented_by=_count(Representation.objects.all(), "represented"),
            n_invitations=_count(Invitation.objects.all()),
            n_participations=_count(Participation.objects.all()),
            n_favorites=_count(EventFavorite.objects.all()),
            n_feeds=_count(CalendarFeed.objects.all()),
            n_guest=_count(GuestProfile.objects.all()),
            n_claims=_count(Claim.objects.all()),
            n_rates=_count(HourlyRate.objects.all()),
            n_declarations=_count(Declaration.objects.all()),
            n_proofs=_count(Proof.objects.all()),
            n_consents=_count(ConsentRecord.objects.all()),
            n_orders=_count(Order.objects.all()),
            n_requests=_count(MembershipRequest.objects.all()),
            n_resignations=_count(Resignation.objects.all()),
            n_tariffs=_count(TariffAssignment.objects.all()),
            n_mandates=_count(Mandate.objects.all()),
            n_push=_count(PushNotificationSubscription.objects.all(), "user__person"),
        )
        .values()
        .get()
    )
    counts = {label: sum(row[name] for name in names) for label, names in COUNTS}
    counts["Mitgliedsanträge"] += membership_services.requests_by_email(person).count()
    warnings = []
    if waiting := membership_services.open_requests_by_email(person).count():
        start = "1 offener Mitgliedsantrag" if waiting == 1 else f"{waiting} offene Mitgliedsanträge"
        verb = "bleibt" if waiting == 1 else "bleiben"
        warnings.append(
            f"{start} mit einer E-Mail-Adresse der Person {verb} stehen; darüber entscheidet die Vereinsleitung."
        )
    roles = [
        f"{assignment.get_kind_display()} ({assignment.department.name if assignment.department else 'Verein'})"
        for assignment in RoleAssignment.objects.filter(person=person).select_related("department")
    ]
    schedules = [
        f"{item.schedule.event.title} ({item.schedule})"
        for item in ScheduleTrainer.objects.filter(person=person)
        .filter(Q(schedule__valid_until__isnull=True) | Q(schedule__valid_until__gte=today))
        .select_related("schedule__event")
        .order_by("schedule__event__title", "schedule__weekday", "schedule__start_time", "pk")
    ]
    represented = [
        item.display_name for item in Person.objects.filter(representatives__representative=person).distinct()
    ]
    return Preview(
        has_user=row["has_user"],
        counts=counts,
        active_membership=row["active_club"] or row["active_department"],
        roles=roles,
        schedules=schedules,
        represented=represented,
        hold=holds.hold_of(person, today),
        warnings=warnings,
    )
