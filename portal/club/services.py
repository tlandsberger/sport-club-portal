"""Abteilungen (Einspartenverein mit genau einer aktiven Abteilung oder Mehrspartenverein) und Absender der Mails."""

from __future__ import annotations

from email.utils import formataddr, parseaddr
from typing import Any

from django.conf import settings
from django.db.models import Count, Q, QuerySet

from .models import Club, Department, MailSettings

REQUEST_CLUB_ATTR = "_portal_club"


def current_club(request: Any = None) -> Club:
    """Der Verein, je Anfrage nur einmal geladen (am ``request`` gemerkt); ohne ``request`` frisch aus der
    Datenbank."""
    if request is None:
        return Club.load()
    club = getattr(request, REQUEST_CLUB_ATTR, None)
    if club is None:
        club = Club.load()
        setattr(request, REQUEST_CLUB_ATTR, club)
    return club


def active_departments() -> QuerySet[Department]:
    return Department.objects.filter(is_active=True)


def single_department() -> Department | None:
    """Die eine aktive Abteilung, wenn es genau eine gibt, sonst ``None``."""
    found = list(active_departments()[:2])
    return found[0] if len(found) == 1 else None


def is_multi_department() -> bool:
    return active_departments().count() > 1


def mail_sender() -> str:
    """Absender aller Mails: Absendername des Vereins mit der Absenderadresse aus den Mail-Einstellungen."""
    address = MailSettings.load().from_address or parseaddr(str(settings.DEFAULT_FROM_EMAIL))[1]
    club = Club.load()
    return formataddr((club.mail_sender_name or club.name, address))


def approval_gaps() -> list[Department]:
    """Aktive Abteilungen, in denen nicht jede Abrechnung freigegeben werden kann: Gibt es keinen Vereinsleiter,
    jede Abteilung ohne Abteilungsleiter oder mit genau einem, der eigene Abrechnungen nicht freigeben darf (seine
    eigenen könnte dann niemand freigeben). Eine Abfrage für alle Abteilungen."""
    from portal.people.models import RoleAssignment, RoleKind

    if RoleAssignment.objects.filter(kind=RoleKind.CLUB_HEAD).exists():
        return []
    heads = Q(roles__kind=RoleKind.DEPARTMENT_HEAD)
    departments = active_departments().annotate(
        heads=Count("roles", filter=heads),
        self_approving=Count("roles", filter=heads & Q(roles__allows_self_approval=True)),
    )
    return [d for d in departments if d.heads == 0 or (d.heads == 1 and d.self_approving == 0)]
