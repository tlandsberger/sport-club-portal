"""Mitgliedschaft in „Zu tun“ (``portal.core.todo``): Mitgliedsanträge entscheiden, neue Austritte und neue
Bankverbindungen zur Kenntnis nehmen, Tarife prüfen – nur für Vereinsleiter (Vereinsadministratoren sehen Anträge und
Austritte, handeln aber nicht). Feste Zahl Abfragen."""

from __future__ import annotations

from collections.abc import Iterator

from django.urls import reverse

from portal.core.areas import CLUB_LABEL, CLUB_SCOPE, Viewer
from portal.core.todo import Todo, count_text

from . import mandates, services, tariffs
from .models import Resignation


def requests(viewer: Viewer) -> Iterator[Todo]:
    if not viewer.offices.club_head:
        return
    count = services.open_request_count(viewer.user)
    if count:
        text = count_text(count, "Mitgliedsantrag entscheiden", "{count} Mitgliedsanträge entscheiden")
        yield Todo(text, CLUB_LABEL, reverse("membership_requests"), CLUB_SCOPE, CLUB_SCOPE)


def resignations(viewer: Viewer) -> Iterator[Todo]:
    if not viewer.offices.club_head:
        return
    count = Resignation.objects.filter(acknowledged_at__isnull=True, withdrawn_at__isnull=True).count()
    if count:
        text = count_text(count, "Austritt zur Kenntnis nehmen", "{count} Austritte zur Kenntnis nehmen")
        yield Todo(text, CLUB_LABEL, reverse("membership_resignations"), CLUB_SCOPE, CLUB_SCOPE)


def tariff_review(viewer: Viewer) -> Iterator[Todo]:
    if not viewer.offices.club_head:
        return
    count = len(tariffs.review())
    if count:
        text = count_text(count, "Tarif prüfen", "{count} Tarife prüfen")
        yield Todo(text, CLUB_LABEL, reverse("membership_tariffs") + "#tarif-pruefen", CLUB_SCOPE, CLUB_SCOPE)


def new_bank_accounts(viewer: Viewer) -> Iterator[Todo]:
    if not viewer.offices.club_head:
        return
    count = mandates.unacknowledged().count()
    if count:
        text = count_text(
            count, "Neue Bankverbindung zur Kenntnis nehmen", "{count} neue Bankverbindungen zur Kenntnis nehmen"
        )
        url = reverse("membership_sepa") + "#neue-bankverbindungen"
        yield Todo(text, CLUB_LABEL, url, CLUB_SCOPE, CLUB_SCOPE)
