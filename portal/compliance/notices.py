"""Benachrichtigungen zu Erklärungen und Nachweisen (Spec 5.6): Push-Benachrichtigung, sonst Mail.

Empfänger sind die, die für die Person antworten (``declarations.answerers``), nicht ``people.services.recipients``.

- ``daily`` (Zeitplaner, 9 bis 20 Uhr Ortszeit): fehlend (je Vorlage, Person und Monat einmal), neue Fassung einer
  abgegebenen Erklärung (je Version einmal und nur, solange sie jünger als 60 Tage ist; im selben Monat nicht
  zusätzlich „fehlt“), läuft ab (je Frist einmal). Einwilligungen fehlen nie; nur wenn eine neue Version mit
  geändertem Inhalt (jünger als 60 Tage) eine frühere Antwort (Ja oder Nein) aufhebt, einmal je Version. Nach einem
  vollständigen Lauf ist der Tag erledigt (Cache).
- ``weekly`` (montags 9 bis 20 Uhr): je Prüfer eine Sammelnachricht über offene Prüfungen und fehlende Nachweise
  seines Bereichs.
- ``coming_of_age`` (9 bis 20 Uhr): am 18. Geburtstag „Prüfe deine Einwilligungen“ an die Person selbst, wenn sie
  einen aktiven Benutzer hat und eine Einwilligung sie betrifft (Spec 5.4); ausgefallene Tage werden bis zu
  ``CATCH_UP_DAYS`` nachgeholt.
- ``proof_rejected``: sofort nach dem Commit, ohne die Begründung.

Schlüssel je Anlass, damit nichts doppelt rausgeht; die verschickten werden vorab geladen (feste Zahl Abfragen).
Verschickte Schlüssel werden nach 90 Tagen aufgeräumt: Einmalige Anlässe müssen deshalb vorher enden (Vorlauf
höchstens ``MAX_REMINDER_DAYS``, neue Fassung nur ``VERSION_DAYS`` lang), sonst ginge die
Nachricht nach dem Aufräumen erneut raus.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Max, Q
from django.urls import reverse
from django.utils import timezone

from portal.club import branding
from portal.club.models import Department
from portal.notifications import services as notifications
from portal.notifications.models import SentNotification
from portal.people import services as people
from portal.people.models import Person

from . import audience, declarations, rights, status
from .models import ConsentRecord, Declaration, Kind, Proof, ProofReview, ProofStatus, TemplateVersion

KIND = "compliance"
FIRST_HOUR, END_HOUR = 9, 20
VERSION_DAYS = 60
CATCH_UP_DAYS = 7
MISSING = (status.State.OPEN, status.State.REJECTED)


def _sent(condition: Q) -> dict[str, datetime]:
    return dict(SentNotification.objects.filter(condition).values_list("key", "created_at"))


def _branding() -> Callable[[Department | None], str]:
    """Name für den Mail-Betreff, je Veranstalter nur einmal geladen."""
    found: dict[int | None, str] = {}

    def name(department: Department | None) -> str:
        key = department.pk if department else None
        if key not in found:
            found[key] = branding.effective(department).name
        return found[key]

    return name


# Sofort


def proof_rejected(proof: Proof) -> None:
    """Nach dem Commit an die Antwortberechtigten, damit sie einen neuen Nachweis einreichen können."""
    pk, person, template = proof.pk, proof.person, proof.version.template
    department = template.department

    def send() -> None:
        prefix = branding.effective(department).name
        for user in declarations.answerers(person):
            notifications.notify(
                user,
                key=f"compliance-rejected-{pk}:{user.pk}",
                kind=KIND,
                title=f"Nachweis von {person} abgelehnt: {template}",
                body="Bitte sieh dir die Rückmeldung unter „Meine Nachweise“ an.",
                url=reverse("compliance_my_records"),
                mail_prefix=prefix,
                department=department,
            )

    transaction.on_commit(send)


# Täglich


def _outdated(entries: list[status.Entry], now: datetime) -> dict[tuple[int, int], int]:
    """Offene Erklärungen, die wegen eines geänderten Inhalts neu abzugeben sind: (Vorlage, Person) → jüngste Version
    mit geändertem Inhalt. Nur wenn die Person zuletzt eine ältere beantwortet hat und die Änderung jünger als
    ``VERSION_DAYS`` ist. Zwei Abfragen."""
    open_ = [e for e in entries if e.template.kind == Kind.DECLARATION and e.state == status.State.OPEN]
    if not open_:
        return {}
    templates = {e.template.pk for e in open_}
    changed = {
        template: (number, pk, created)
        for template, number, pk, created in TemplateVersion.objects.filter(
            template__in=templates, content_changed=True
        )
        .order_by("number")
        .values_list("template_id", "number", "pk", "created_at")
    }
    answered = (
        Declaration.objects.filter(version__template__in=templates, person_id__in={e.person.pk for e in open_})
        .order_by()
        .values_list("version__template_id", "person_id")
        .annotate(Max("version__number"))
    )
    found = {}
    for template, person, highest in answered:
        if template not in changed:
            continue
        number, pk, created = changed[template]
        if highest < number and now - created < timedelta(days=VERSION_DAYS):
            found[(template, person)] = pk
    return found


def _whose(entry: status.Entry, own: bool) -> str:
    what = "Erklärung" if entry.template.kind == Kind.DECLARATION else "Nachweis"
    article = "Die" if entry.template.kind == Kind.DECLARATION else "Der"
    if own:
        mine = "Deine" if entry.template.kind == Kind.DECLARATION else "Dein"
        return f"{mine} {what} „{entry.template}“"
    return f"{article} {what} „{entry.template}“ von {entry.person}"


def daily(now: datetime | None = None) -> None:
    """Erinnerungen an fehlende, neu gefasste und bald ablaufende Erklärungen und Nachweise."""
    local = timezone.localtime(now or timezone.now())
    if not FIRST_HOUR <= local.hour < END_HOUR:
        return
    today = local.date()
    # Der Zeitplaner ruft alle paar Minuten: nach einem vollständigen Lauf des Tages nicht neu rechnen.
    done = f"compliance-daily-{today:%Y-%m-%d}"
    if cache.get(done):
        return
    _remind(local)
    _remind_consents(local)
    cache.set(done, True, timeout=24 * 60 * 60)


def _remind(local: datetime) -> None:
    today = local.date()
    entries = [
        e
        for e in status.for_templates(today=today, kinds=status.TRAINER_KINDS)
        if e.state in MISSING or e.state == status.State.EXPIRING
    ]
    if not entries:
        return
    month = f"{today:%Y-%m}"
    sent = _sent(
        Q(key__startswith="compliance-open-", key__contains=f"-{month}:")
        | Q(key__startswith="compliance-version-")
        | Q(key__startswith="compliance-expiring-")
    )
    outdated = _outdated(entries, local)
    users = declarations.answerers_of({e.person.pk for e in entries})
    prefix = _branding()
    url = reverse("compliance_my_records")
    for entry in entries:
        template, person = entry.template, entry.person
        version = outdated.get((template.pk, person.pk))
        for user in users.get(person.pk, []):
            whose = _whose(entry, user.person_id == person.pk)
            if entry.state == status.State.EXPIRING:
                key = f"compliance-expiring-{entry.answer.pk}-{entry.valid_until}:{user.pk}"
                title = f"Nachweis läuft ab: {template}"
                body = f"{whose} ist nur noch bis zum {entry.valid_until:%d.%m.%Y} gültig."
            else:
                key = f"compliance-open-{template.pk}-{person.pk}-{month}:{user.pk}"
                kind = "Erklärung" if template.kind == Kind.DECLARATION else "Nachweis"
                title = f"{kind} fehlt: {template}"
                body = f"{whose} fehlt noch. Du erledigst das unter „Meine Nachweise“."
            if version is not None:
                changed = f"compliance-version-{version}-{person.pk}:{user.pk}"
                when = sent.get(changed)
                if when is None:
                    key, title = changed, f"Neue Fassung: {template}"
                    body = f"{whose} muss neu abgegeben werden, weil sich der Text geändert hat."
                elif f"{timezone.localtime(when):%Y-%m}" == month:
                    continue
            if key in sent:
                continue
            notifications.notify(
                user,
                key=key,
                kind=KIND,
                title=title,
                body=body,
                url=url,
                mail_prefix=prefix(template.department),
                department=template.department,
            )


def _reopened(now: datetime) -> list[tuple[status.Entry, int]]:
    """Offene Einwilligungen, die vor einer neuen Version mit geändertem Inhalt beantwortet waren (Ja oder Nein;
    wer nie geantwortet hat, bekommt nichts), je mit der ID dieser Version, solange sie jünger als ``VERSION_DAYS``
    ist. Feste Zahl Abfragen."""
    changed = {
        version.template_id: version
        for version in TemplateVersion.objects.filter(
            template__kind=Kind.CONSENT,
            template__is_active=True,
            content_changed=True,
            number__gt=1,
            created_at__gt=now - timedelta(days=VERSION_DAYS),
        )
        .select_related("template")
        .order_by("number")
    }
    if not changed:
        return []
    templates = [version.template for version in changed.values()]
    open_ = [e for e in status.for_templates(templates, now.date()) if e.state == status.State.OPEN]
    if not open_:
        return []
    answered = set(
        ConsentRecord.objects.filter(
            version__template__in=templates, person_id__in={e.person.pk for e in open_}
        ).values_list("person_id", "version__template_id", "version__number")
    )
    before = {(person, template) for person, template, number in answered if number < changed[template].number}
    return [(e, changed[e.template.pk].pk) for e in open_ if (e.person.pk, e.template.pk) in before]


def _remind_consents(local: datetime) -> None:
    reopened = _reopened(local)
    if not reopened:
        return
    sent = _sent(Q(key__startswith="compliance-consent-"))
    users = declarations.answerers_of({entry.person.pk for entry, _ in reopened})
    prefix = _branding()
    for entry, version in reopened:
        template, person = entry.template, entry.person
        for user in users.get(person.pk, []):
            key = f"compliance-consent-{version}-{person.pk}:{user.pk}"
            if key in sent:
                continue
            whose = "" if user.person_id == person.pk else f" ({person})"
            notifications.notify(
                user,
                key=key,
                kind=KIND,
                title=f"Einwilligung geändert: {template}{whose}",
                body=f"Die Einwilligung „{template}“ wurde geändert. Bitte entscheide neu.",
                url=reverse("compliance_consent", args=[person.pk, template.pk]),
                mail_prefix=prefix(template.department),
                department=template.department,
            )


# Volljährigkeit


def coming_of_age(today: date | None = None) -> None:
    """Zum 18. Geburtstag daran erinnern, die bisher von den Vertretern erteilten Einwilligungen zu prüfen; bis zu
    ``CATCH_UP_DAYS`` danach, falls der Lauf ausfiel. Ohne ``today`` (Zeitplaner) nur zwischen 9 und 20 Uhr
    Ortszeit."""
    if today is None:
        local = timezone.localtime()
        if not FIRST_HOUR <= local.hour < END_HOUR:
            return
        today = local.date()
    before = today - timedelta(days=CATCH_UP_DAYS + 1)
    years = {day.year - people.ADULT_AGE for day in (before, today)}
    born = Person.objects.filter(birth_date__year__in=years, user__is_active=True).select_related("user")
    persons = [person for person in born if people.is_adult(person, today) and not people.is_adult(person, before)]
    if not persons:
        return
    # Der Schlüssel trägt das Jahr des Geburtstags, damit ein Nachholen über den Jahreswechsel nicht doppelt zählt.
    keys = {
        person.pk: f"compliance-adult-{person.pk}-{person.birth_date.year + people.ADULT_AGE}"
        for person in persons
        if person.birth_date is not None
    }
    sent = _sent(Q(key__in=keys.values()))
    persons = [person for person in persons if keys[person.pk] not in sent]
    if not persons:
        return
    affected = status.for_persons(persons, today, [Kind.CONSENT])
    if not affected:
        return
    prefix = _branding()(None)
    for person in persons:
        if person.pk in affected:
            notifications.notify(
                person.user,
                key=keys[person.pk],
                kind=KIND,
                title="Prüfe deine Einwilligungen",
                body="Du bist jetzt volljährig und entscheidest selbst über deine Einwilligungen. Was deine "
                "Vertreter entschieden haben, gilt weiter, bis du es änderst.",
                url=reverse("people:my_data"),
                mail_prefix=prefix,
            )


# Wöchentlich


def weekly(now: datetime | None = None) -> None:
    """Montags an die Prüfer: wie viel in ihrem Bereich zu prüfen ist und wie viele Nachweise fehlen."""
    local = timezone.localtime(now or timezone.now())
    if local.weekday() != 0 or not FIRST_HOUR <= local.hour < END_HOUR:
        return
    today = local.date()
    year, week, _ = today.isocalendar()
    sent = _sent(Q(key__startswith="compliance-weekly-", key__endswith=f"-{year}-{week:02d}"))
    scopes = rights.ReviewScope.of_leaders()
    users = [
        user
        for user in get_user_model().objects.filter(person_id__in=scopes, is_active=True)
        if f"compliance-weekly-{user.pk}-{year}-{week:02d}" not in sent
    ]
    if not users:
        return
    pending = list(
        Proof.objects.filter(status=ProofStatus.SUBMITTED, version__template__is_active=True).select_related(
            "version__template"
        )
    )
    missing = [
        e
        for e in status.for_templates(today=today, kinds=[Kind.PROOF])
        if e.template.kind == Kind.PROOF and e.state in MISSING
    ]
    if not pending and not missing:
        return
    organizers = audience.organizers_of(today)
    reviewed = set(ProofReview.objects.filter(proof__in=pending).values_list("proof_id", "reviewer_id"))
    prefix = _branding()(None)
    for user in users:
        scope = scopes[user.person_id]
        to_check = sum(
            scope.allows(proof.version.template, proof.person_id, rights.organizers_in(organizers, proof.person_id))
            for proof in pending
            if (proof.pk, user.pk) not in reviewed
        )
        absent = sum(
            scope.allows(entry.template, entry.person.pk, rights.organizers_in(organizers, entry.person.pk))
            for entry in missing
        )
        if to_check or absent:
            notifications.notify(
                user,
                key=f"compliance-weekly-{user.pk}-{year}-{week:02d}",
                kind=KIND,
                title="Nachweise: Stand der Woche",
                body=f"Zu prüfen: {to_check}. Fehlende Nachweise: {absent}.",
                url=reverse("compliance_review_start" if to_check else "compliance_overview_start"),
                mail_prefix=prefix,
            )
