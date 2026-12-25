"""SEPA-Mandate: aus einem angenommenen Mitgliedsantrag (``create_from_request``), neue Bankverbindung unter „Meine
Daten“ (``replace``), von Papier (``record_paper``), Ende mit dem Austritt aus dem Verein und Wiederaufleben beim
Zurücknehmen (Empfänger der Signale aus ``signals``), maskiert anzeigen (``masked``), volle IBAN nur für
Vereinsleiter (``reveal``, protokolliert). Bankdaten erscheinen nie im Klartext in Protokoll, Mails oder
Benachrichtigungen.

Regeln:

- Mandatsreferenz ``M-<JJJJ>-<NNNNN>``, fortlaufend je Jahr; der Zähler (``MandateNumber``) sorgt dafür, dass
  Referenzen gelöschter Mandate nie neu vergeben werden.
- Ein Mandat gilt für alle Mitgliedschaften der Person; ein neues beendet ein noch laufendes (heute).
- Es läuft bis einschließlich ``ended_on``; mit dem Austritt aus dem Verein endet es zum Austrittsdatum (``ended_on``
  in der Zukunft, ``ended_resignation``). Eine neue Bankverbindung in der Kündigungszeit endet ebenso.
- Endet die Mitgliedschaft ohne Austrittserklärung, beendet der tägliche Job das Mandat (``ended_automatically``). Wird
  dieser Austritt außerhalb der Mitgliedschaft zurückgenommen oder verlegt, läuft es wieder (``sync``).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.db.models.functions import Length
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Club
from portal.core import audit, crypto
from portal.core.models import Area
from portal.notifications.services import notify
from portal.people.models import ClubMembership, Person, RoleKind

from . import config, rights
from .mandates_validation import BANK_UNREADABLE, mask_iban, normalize_bic, normalize_iban
from .models import Mandate, MandateKind, MandateNumber, MembershipRequest, MembershipSettings, Resignation

PLACEHOLDER = "{Mandatsreferenz}"
REPLACED_BY_REQUEST = "Neues SEPA-Mandat aus dem Mitgliedsantrag"
REPLACED_BY_OWN = "Neue Bankverbindung unter „Meine Daten“"
REPLACED_BY_PAPER = "Neues SEPA-Mandat auf Papier erfasst"
RESIGNATION_REASON = "Austritt aus dem Verein"
HOLDER_MISSING = "Bitte gib den Kontoinhaber an."
NO_CREDITOR_ID = (
    "Der Verein hat noch keine Gläubiger-ID eingetragen. Zurzeit lässt sich keine Bankverbindung angeben; wende "
    "dich bitte an den Verein."
)
NOT_A_MEMBER = "Ein SEPA-Mandat für den Mitgliedsbeitrag lässt sich nur für Vereinsmitglieder angeben."
MEMBERSHIP_ENDED = "Mitgliedschaft beendet"
GRANTED_IN_FUTURE = "Das Datum der Erteilung darf nicht in der Zukunft liegen."
NOTIFICATION_KIND = "membership"


def next_reference() -> str:
    """Nächste Mandatsreferenz ``M-<JJJJ>-<NNNNN>``; höhere vorhandene Referenzen dieses Formats zählen mit. Nur
    innerhalb der Transaktion aufrufen, die das Mandat speichert."""
    year = timezone.localdate().year
    prefix = f"M-{year}-"
    highest = (
        Mandate.objects.filter(reference__regex=rf"^M-{year}-[0-9]+$")
        .order_by(Length("reference").desc(), "-reference")
        .values_list("reference", flat=True)
        .first()
    )
    counter, _ = MandateNumber.objects.select_for_update().get_or_create(year=year)
    counter.last = max(counter.last, int(highest.removeprefix(prefix)) if highest else 0) + 1
    counter.save(update_fields=["last"])
    return f"{prefix}{counter.last:05d}"


def running(on: date | None = None) -> Q:
    """Bedingung „läuft am Tag ``on``“ (Vorgabe heute): erteilt bis dahin und noch nicht beendet."""
    day = on or timezone.localdate()
    return Q(granted_on__lte=day) & (Q(ended_on__isnull=True) | Q(ended_on__gte=day))


def active_of(person: Person, on: date | None = None) -> Mandate | None:
    """Das am Tag ``on`` (Vorgabe heute) laufende Mandat der Person; bei Überschneidung (am Tag des Ersetzens) das
    zuletzt angelegte – auch wenn es wie ein Mandat von Papier ein früheres Erteilungsdatum hat."""
    return Mandate.objects.filter(running(on), person=person).order_by("-pk").first()


def active_for(person_ids: list[int], on: date | None = None) -> dict[int, Mandate]:
    """Laufende Mandate je Person, eine Abfrage (Listen, Export); bei Überschneidung das zuletzt angelegte."""
    found: dict[int, Mandate] = {}
    for mandate in Mandate.objects.filter(running(on), person_id__in=person_ids).order_by("pk"):
        found[mandate.person_id] = mandate
    return found


def is_member(person: Person, on: date | None = None) -> bool:
    """Vereinsmitglied und nicht ausgetreten (``left_on`` leer oder ab ``on``, Vorgabe heute) – auch mit Eintritt in der
    Zukunft (z. B. zum Monatsersten). Nur dann lässt sich ein SEPA-Mandat angeben bzw. erfassen."""
    day = on or timezone.localdate()
    return ClubMembership.objects.filter(person=person).filter(Q(left_on__isnull=True) | Q(left_on__gte=day)).exists()


def _text(reference: str) -> str:
    """Mandatstext der Vereinseinstellungen mit eingesetzten Werten (Schnappschuss beim Mandat)."""
    stored = MembershipSettings.load()
    return config.render_mandate_text(
        stored.mandate_text, creditor_id=stored.creditor_id, club_name=Club.load().name, reference=reference
    )


def _end_running(person: Person, day: date, reason: str, by: Any) -> None:
    """Laufende Mandate der Person enden am Tag ``day`` (auch eines, das sonst erst mit dem Austritt endet)."""
    for old in Mandate.objects.filter(person=person).filter(Q(ended_on__isnull=True) | Q(ended_on__gt=day)):
        old.ended_on, old.ended_reason, old.ended_resignation = day, reason, None
        old.ended_automatically = False
        old.save(update_fields=["ended_on", "ended_reason", "ended_resignation", "ended_automatically"])
        audit.log(
            Area.MEMBERSHIP,
            "mandate_end",
            f"SEPA-Mandat {old.reference} von „{person}“ beendet ({reason})",
            actor=by,
            person_id=person.pk,
        )


def _pending_resignation(person: Person) -> Resignation | None:
    """Erklärter, noch nicht wirksamer Austritt aus dem Verein: Ein neues Mandat endet mit ihm."""
    return (
        Resignation.objects.filter(
            person=person, department__isnull=True, withdrawn_at__isnull=True, left_on__gte=timezone.localdate()
        )
        .order_by("-pk")
        .first()
    )


def _ending(person: Person) -> dict[str, Any]:
    found = _pending_resignation(person)
    if found is None:
        return {}
    return {"ended_on": found.left_on, "ended_reason": RESIGNATION_REASON, "ended_resignation": found}


@transaction.atomic
def create_from_request(request: MembershipRequest, person: Person, *, by: Any) -> Mandate:
    """Mandat aus dem Mitgliedsantrag speichern: Bankdaten verschlüsselt übernommen (ohne zu entschlüsseln, damit
    es auch nach einem Schlüsselwechsel nicht scheitert), Mandatsreferenz vergeben und im gespeicherten Mandatstext
    eingesetzt, erteilt am Tag der Zustimmung im Antrag. Ein laufendes Mandat der Person endet heute. Protokolliert
    ohne Bankdaten."""
    reference = next_reference()
    today = timezone.localdate()
    agreed = request.mandate_agreed_at or request.confirmed_at or request.created_at
    _end_running(person, today, REPLACED_BY_REQUEST, by)
    mandate = Mandate.objects.create(
        person=person,
        holder_encrypted=request.account_holder_encrypted,
        iban_encrypted=request.iban_encrypted,
        bic=request.bic,
        reference=reference,
        granted_on=min(timezone.localdate(agreed), today) if agreed else today,
        kind=MandateKind.REQUEST,
        text=request.mandate_text.replace(PLACEHOLDER, reference),
        acknowledged_at=timezone.now(),
        **_ending(person),
    )
    audit.log(
        Area.MEMBERSHIP,
        "mandate_create",
        f"SEPA-Mandat {reference} für „{person}“ aus dem Mitgliedsantrag gespeichert",
        actor=by,
        person_id=person.pk,
    )
    return mandate


def _clean_bank(holder: str, iban: str, bic: str) -> tuple[str, str, str]:
    errors: list[str] = []
    holder = " ".join((holder or "").split())
    if not holder:
        errors.append(HOLDER_MISSING)
    try:
        iban = normalize_iban(iban or "")
    except ValidationError as problem:
        errors.extend(problem.messages)
    try:
        bic = normalize_bic(bic or "")
    except ValidationError as problem:
        errors.extend(problem.messages)
    if not MembershipSettings.load().creditor_id:
        errors.append(NO_CREDITOR_ID)
    if errors:
        raise ValidationError(errors)
    return holder, iban, bic


def _create(person: Person, holder: str, iban: str, bic: str, *, kind: str, granted_on: date, **extra: Any) -> Mandate:
    reference = next_reference()
    mandate = Mandate(
        person=person,
        bic=bic,
        reference=reference,
        granted_on=granted_on,
        kind=kind,
        # Auf Papier erteilt: Der Text steht auf dem Original, nicht der aktuelle Portaltext.
        text="" if kind == MandateKind.PAPER else _text(reference),
        **_ending(person),
        **extra,
    )
    mandate.set_bank(holder, iban)
    mandate.save()
    return mandate


def replace(person: Person, holder: str, iban: str, bic: str, *, by: Any) -> Mandate:
    """Neue Bankverbindung unter „Meine Daten“: neues Mandat (Art „Meine Daten“, erteilt heute), ein laufendes endet
    heute. Nur wer für die Person handelt (``rights.acts_for``: die Person selbst, wenn nicht minderjährig, und ihre
    Vertreter); sonst ``PermissionDenied``. Fehlerhafte Eingaben: ``ValidationError``. Danach ein Hinweis an die
    Vereinsleiter (ohne Bankdaten); in „Zu tun“ bis zur Kenntnisnahme."""
    if not rights.acts_for(by, person):
        raise PermissionDenied
    holder, iban, bic = _clean_bank(holder, iban, bic)
    today = timezone.localdate()
    if not is_member(person, today):
        raise ValidationError(NOT_A_MEMBER)
    with transaction.atomic():
        _end_running(person, today, REPLACED_BY_OWN, by)
        mandate = _create(person, holder, iban, bic, kind=MandateKind.OWN, granted_on=today)
        audit.log(
            Area.MEMBERSHIP,
            "mandate_create",
            f"SEPA-Mandat {mandate.reference} für „{person}“ unter „Meine Daten“ erteilt",
            actor=by,
            person_id=person.pk,
        )
    transaction.on_commit(lambda: _notify_heads(mandate, by))
    return mandate


def record_paper(person: Person, holder: str, iban: str, bic: str, granted_on: date, *, by: Any) -> Mandate:
    """Mandat von Papier erfassen (Bestandsmitglieder), nur Vereinsleiter; ein laufendes endet heute. Gilt gleich als
    zur Kenntnis genommen."""
    if not rights.is_head(by):
        raise PermissionDenied
    holder, iban, bic = _clean_bank(holder, iban, bic)
    today = timezone.localdate()
    if granted_on > today:
        raise ValidationError(GRANTED_IN_FUTURE)
    if not is_member(person, today):
        raise ValidationError(NOT_A_MEMBER)
    with transaction.atomic():
        _end_running(person, today, REPLACED_BY_PAPER, by)
        mandate = _create(
            person, holder, iban, bic, kind=MandateKind.PAPER, granted_on=granted_on, acknowledged_at=timezone.now()
        )
        audit.log(
            Area.MEMBERSHIP,
            "mandate_create",
            f"SEPA-Mandat {mandate.reference} für „{person}“ auf Papier erfasst (erteilt am {granted_on:%d.%m.%Y})",
            actor=by,
            person_id=person.pk,
        )
    return mandate


def _notify_heads(mandate: Mandate, by: Any) -> None:
    """Hinweis „Neue Bankverbindung“ an die Vereinsleiter, ohne Bankdaten."""
    heads = get_user_model().objects.filter(person__role_assignments__kind=RoleKind.CLUB_HEAD, is_active=True)
    skipped = getattr(by, "pk", None)
    for user in heads.distinct().order_by("pk"):
        if user.pk == skipped:
            continue
        notify(
            user,
            key=f"membership:mandate:{mandate.pk}:{user.pk}",
            kind=NOTIFICATION_KIND,
            title="Neue Bankverbindung",
            body=f"Für {mandate.person.display_name} gibt es ein neues SEPA-Mandat ({mandate.reference}).",
            url=reverse("membership_sepa") + "#neue-bankverbindungen",
        )


# Austritt aus dem Verein (Empfänger der Signale aus ``signals``; in der Transaktion des Austritts)


def end_for_resignation(resignation: Resignation, *, by: Any = None) -> None:
    """Austritt aus dem Verein erklärt: Die laufenden Mandate der Person enden zum Austrittsdatum."""
    if resignation.department_id is not None:
        return
    person = resignation.person
    # Nur offene Mandate und solche, die schon mit einem Austritt enden – nie ein aus anderem Grund beendetes
    # (z. B. ersetztes), auch nicht bei einem rückwirkenden Austritt.
    for mandate in Mandate.objects.filter(person=person).filter(
        Q(ended_on__isnull=True) | Q(ended_resignation__isnull=False, ended_on__gt=resignation.left_on)
    ):
        mandate.ended_on, mandate.ended_reason = max(resignation.left_on, mandate.granted_on), RESIGNATION_REASON
        mandate.ended_resignation = resignation
        mandate.save(update_fields=["ended_on", "ended_reason", "ended_resignation"])
        audit.log(
            Area.MEMBERSHIP,
            "mandate_end",
            f"SEPA-Mandat {mandate.reference} von „{person}“ endet mit dem Austritt zum {resignation.left_on:%d.%m.%Y}",
            actor=by,
            person_id=person.pk,
        )


def follow_resignation_date(resignation: Resignation, *, by: Any = None) -> None:
    """Austrittsdatum geändert: Die mit dem Austritt endenden Mandate enden zum neuen Datum."""
    for mandate in resignation.ended_mandates.all():
        day = max(resignation.left_on, mandate.granted_on)
        if mandate.ended_on == day:
            continue
        mandate.ended_on = day
        mandate.save(update_fields=["ended_on"])
        audit.log(
            Area.MEMBERSHIP,
            "mandate_end",
            f"SEPA-Mandat {mandate.reference} von „{resignation.person}“ endet jetzt zum "
            f"{resignation.left_on:%d.%m.%Y}",
            actor=by,
            person_id=resignation.person_id,
        )


def revive_for_resignation(resignation: Resignation, *, by: Any = None) -> None:
    """Austritt zurückgenommen: Die durch ihn beendeten Mandate laufen weiter."""
    for mandate in resignation.ended_mandates.all():
        mandate.ended_on, mandate.ended_reason, mandate.ended_resignation = None, "", None
        mandate.save(update_fields=["ended_on", "ended_reason", "ended_resignation"])
        audit.log(
            Area.MEMBERSHIP,
            "mandate_revive",
            f"SEPA-Mandat {mandate.reference} von „{resignation.person}“ läuft weiter (Austritt zurückgenommen)",
            actor=by,
            person_id=resignation.person_id,
        )


def on_declared(sender: Any, resignation: Resignation, by: Any = None, **kwargs: Any) -> None:
    end_for_resignation(resignation, by=by)


def on_date_changed(sender: Any, resignation: Resignation, by: Any = None, **kwargs: Any) -> None:
    follow_resignation_date(resignation, by=by)


def on_withdrawn(sender: Any, resignation: Resignation, by: Any = None, **kwargs: Any) -> None:
    revive_for_resignation(resignation, by=by)


def end_for_left_members() -> int:
    """Täglicher Job (Ruling T5-6): Endet die Vereinsmitgliedschaft auf anderem Weg als über einen erklärten Austritt
    (z. B. von der Vereinsverwaltung auf der Personenseite), enden offene Mandate der Person, sobald der Austritt
    wirksam ist (Austrittsdatum vor heute; ein künftiges lässt sich noch korrigieren), zum Austrittsdatum
    (nie vor der Erteilung), Grund „Mitgliedschaft beendet“. Liefert die Zahl der beendeten Mandate."""
    left: dict[int, date] = {
        person_id: left_on
        for person_id, left_on in ClubMembership.objects.filter(left_on__lt=timezone.localdate()).values_list(
            "person_id", "left_on"
        )
        if left_on is not None
    }
    count = 0
    if not left:
        return count
    for mandate in Mandate.objects.filter(person_id__in=list(left), ended_on__isnull=True).select_related("person"):
        with transaction.atomic():
            day = max(left[mandate.person_id], mandate.granted_on)
            updated = Mandate.objects.filter(pk=mandate.pk, ended_on__isnull=True).update(
                ended_on=day, ended_reason=MEMBERSHIP_ENDED, ended_automatically=True
            )
            if not updated:
                continue
            audit.log(
                Area.MEMBERSHIP,
                "mandate_end",
                f"SEPA-Mandat {mandate.reference} von „{mandate.person}“ endet zum {day:%d.%m.%Y} ({MEMBERSHIP_ENDED})",
                actor=None,
                person_id=mandate.person_id,
            )
            count += 1
    return count


def end_for_left_members_job() -> None:
    end_for_left_members()


def revive_ended_automatically(person: Person, left_on: date, *, by: Any = None) -> None:
    """Der Vereinsaustritt zum ``left_on`` wurde außerhalb der Mitgliedschaft zurückgenommen oder verlegt: Hat der
    tägliche Job das zuletzt angelegte Mandat der Person zu diesem Datum beendet, läuft es weiter. Ein neueres Mandat
    geht vor. Liegt das neue Datum auch zurück, beendet der Job es in der Nacht erneut."""
    mandate = Mandate.objects.filter(person=person).order_by("-pk").first()
    if mandate is None or not mandate.ended_automatically or mandate.ended_on != max(left_on, mandate.granted_on):
        return
    mandate.ended_on, mandate.ended_reason, mandate.ended_automatically = None, "", False
    mandate.save(update_fields=["ended_on", "ended_reason", "ended_automatically"])
    audit.log(
        Area.MEMBERSHIP,
        "mandate_revive",
        f"SEPA-Mandat {mandate.reference} von „{person}“ läuft weiter (Austritt geändert bzw. zurückgenommen)",
        actor=by,
        person_id=person.pk,
    )


# Anzeige


def masked(mandate: Mandate) -> str:
    """IBAN als „•••• 1234“; lässt sie sich nicht entschlüsseln, ein Hinweis statt eines Fehlers."""
    try:
        return mask_iban(crypto.decrypt(mandate.iban_encrypted))
    except crypto.DecryptError:
        return BANK_UNREADABLE


def holder(mandate: Mandate) -> str:
    """Kontoinhaber; lässt er sich nicht entschlüsseln, ein Hinweis statt eines Fehlers."""
    try:
        return crypto.decrypt(mandate.holder_encrypted)
    except crypto.DecryptError:
        return BANK_UNREADABLE


def reveal(mandate: Mandate, *, by: Any) -> str:
    """Volle IBAN, nur für Vereinsleiter (sonst ``PermissionDenied``); jeder Abruf wird protokolliert (ohne die IBAN).
    Lässt sie sich nicht entschlüsseln: ``crypto.DecryptError`` (dann ohne Protokoll)."""
    if not rights.is_head(by):
        raise PermissionDenied
    iban = crypto.decrypt(mandate.iban_encrypted)
    audit.log(
        Area.MEMBERSHIP,
        "mandate_reveal",
        f"Volle IBAN des SEPA-Mandats {mandate.reference} von „{mandate.person}“ angezeigt",
        actor=by,
        person_id=mandate.person_id,
    )
    return iban


# Neue Bankverbindungen zur Kenntnis


def unacknowledged() -> QuerySet[Mandate]:
    """Neue Bankverbindungen unter „Meine Daten“, die die Vereinsleitung noch nicht zur Kenntnis genommen hat."""
    return Mandate.objects.filter(kind=MandateKind.OWN, acknowledged_at__isnull=True)


def acknowledge(mandate: Mandate, *, by: Any) -> None:
    """Neue Bankverbindung zur Kenntnis nehmen, nur Vereinsleiter."""
    if not rights.is_head(by):
        raise PermissionDenied
    updated = Mandate.objects.filter(pk=mandate.pk, acknowledged_at__isnull=True).update(acknowledged_at=timezone.now())
    if updated:
        audit.log(
            Area.MEMBERSHIP,
            "mandate_acknowledge",
            f"Neue Bankverbindung von „{mandate.person}“ (SEPA-Mandat {mandate.reference}) zur Kenntnis genommen",
            actor=by,
            person_id=mandate.person_id,
        )
