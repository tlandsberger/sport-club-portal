"""Nachweise (Spec 5.5): einreichen, direkt erfassen, prüfen, Führungszeugnis-Vermerk, Anhänge und ihr Stand.

- **Einreichen:** die Person bzw. ihre Vertreter (``declarations.answerers``); **direkt erfassen** und **prüfen**: der
  Prüferkreis aus ``rights.can_record`` / ``can_review``. Eine direkte Erfassung zählt als Prüfung dessen, der sie
  erfasst (beim Vier-Augen-Prinzip als erste).
- **Führungszeugnis:** nur der Vermerk „eingesehen am … · kein einschlägiger Eintrag“, nie eine Datei. Höchstens ein
  angenommener Vermerk je Person; „nicht bestätigen“ löscht die Meldung ohne Grund.
- **Anhänge:** PDF/JPG/PNG bis 10 MB unter ``MEDIA_ROOT/nachweise/<Person>/<Zufall>.<Endung>``; ausgeliefert nur über
  ``response`` nach Rechteprüfung in der View. Geprüft werden Endung und Größe, der Inhalt nicht: Content-Type aus der
  Endung, ``nosniff`` und eigene, enge Content-Security-Policy. Die Datei verschwindet mit dem Datensatz
  (``post_delete``).
"""

from __future__ import annotations

import calendar
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import PurePosixPath
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet
from django.http import FileResponse
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Department
from portal.core import audit
from portal.core.audit import Area
from portal.events.attachments import clean_filename, file_response
from portal.notifications.services import notify
from portal.people import rights as people_rights
from portal.people.models import Person

from . import audience, catalog, declarations, notices, rights, status
from .models import Feature, Kind, Proof, ProofReview, ProofStatus, Template, TemplateVersion

ALLOWED = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_BYTES = 10 * 1024 * 1024
POLICE_DECLINED = "Dein Führungszeugnis konnte nicht bestätigt werden. Bitte sprich die Leitung an."
SECOND_PERSON = "Es braucht eine zweite Person."


class ProofError(Exception):
    """Verstoß gegen eine Regel; der Text ist für die Oberfläche."""


def is_police(template: Template) -> bool:
    return template.feature == Feature.POLICE_CERTIFICATE


def needed_reviews(template: Template) -> int:
    return 2 if template.four_eyes else 1


def valid_until(template: Template, issued_on: date) -> date | None:
    """Ausstellungsdatum plus Gültigkeit in Monaten (am Monatsende gekürzt); unbefristet ``None``."""
    if not template.validity_months:
        return None
    months = issued_on.month - 1 + template.validity_months
    year, month = issued_on.year + months // 12, months % 12 + 1
    return date(year, month, min(issued_on.day, calendar.monthrange(year, month)[1]))


# Stand


def _rank(proof: Proof) -> date:
    return proof.valid_until or date.max


def answers(
    templates: Sequence[Template], person_ids: Collection[int], today: date
) -> dict[tuple[int, int], status.Answer]:
    """Stände für ``status.register_answers`` in einer Abfrage: gültig (bzw. läuft ab im Vorlauf) vor eingereicht,
    dann abgelehnt (wenn die jüngste Meldung abgelehnt ist); Abgelaufenes zählt nicht."""
    by_pk = {template.pk: template for template in templates}
    grouped: dict[tuple[int, int], list[Proof]] = {}
    rows = Proof.objects.filter(version__template__in=templates, person_id__in=person_ids).select_related("version")
    for row in rows.order_by("submitted_at", "pk"):
        grouped.setdefault((row.version.template_id, row.person_id), []).append(row)
    found = {}
    for key, proofs in grouped.items():
        template = by_pk[key[0]]
        valid = [p for p in proofs if p.status == ProofStatus.ACCEPTED and (p.valid_until or date.max) >= today]
        pending = [p for p in proofs if p.status == ProofStatus.SUBMITTED]
        if valid:
            best = max(valid, key=_rank)
            expiring = best.valid_until is not None and (best.valid_until - today).days <= template.reminder_days
            if not expiring:
                found[key] = status.Answer(status.State.VALID, best.valid_until, best)
                continue
            if not pending:
                found[key] = status.Answer(status.State.EXPIRING, best.valid_until, best)
                continue
        if pending:
            found[key] = status.Answer(status.State.PENDING, None, pending[-1])
        elif proofs[-1].status == ProofStatus.REJECTED:
            found[key] = status.Answer(status.State.REJECTED, None, proofs[-1])
    return found


def answered_versions(versions: Sequence[TemplateVersion]) -> Iterable[int]:
    """Versionen mit Nachweisen (``catalog.register_usage``)."""
    return Proof.objects.filter(version__in=versions).values_list("version_id", flat=True).distinct()


def entry_for(person: Person, template: Template, today: date | None = None) -> status.Entry | None:
    """Stand des Nachweises, wenn er von der Person verlangt wird."""
    if template.kind != Kind.PROOF:
        return None
    return next((e for e in status.for_person(person, today, [Kind.PROOF]) if e.template.pk == template.pk), None)


# Rechte am einzelnen Nachweis


def can_see(user: Any, proof: Proof) -> bool:
    """Nachweis und Datei sehen: wer für die Person antwortet und die Prüfer."""
    return declarations.can_answer(user, proof.person) or rights.can_review(user, proof)


# Einreichen und erfassen


def _check_upload(template: Template, upload: Any) -> str:
    """Dateiname nach Prüfung; leer ohne Datei."""
    if upload is None:
        return ""
    if is_police(template):
        raise ProofError("Beim Führungszeugnis wird keine Datei gespeichert. Lege es der Leitung zur Einsicht vor.")
    if not template.allows_attachment:
        raise ProofError("Zu diesem Nachweis gehört keine Datei.")
    filename = clean_filename(upload.name)
    if PurePosixPath(filename).suffix.lower() not in ALLOWED:
        raise ProofError("Erlaubt sind nur PDF, JPG und PNG.")
    if not upload.size:
        raise ProofError("Die Datei ist leer.")
    if upload.size > MAX_BYTES:
        raise ProofError("Die Datei ist zu groß (höchstens 10 MB).")
    return filename


def _require_none_pending(person: Person, template: Template) -> None:
    """Höchstens ein ungeprüfter Nachweis je Person und Vorlage, damit klar ist, welcher geprüft wird."""
    if Proof.objects.filter(person=person, version__template=template, status=ProofStatus.SUBMITTED).exists():
        raise ProofError("Es liegt schon ein eingereichter Nachweis vor, der noch geprüft wird.")


def _prepare(person: Person, template: Template, issued_on: date, upload: Any, today: date) -> Proof:
    entry = entry_for(person, template, today)
    if entry is None:
        raise ProofError("Dieser Nachweis wird von der Person nicht verlangt.")
    template = entry.template
    if issued_on > today:
        raise ProofError("Das Datum liegt in der Zukunft.")
    filename = _check_upload(template, upload)
    _require_none_pending(person, template)
    version = catalog.current_version(template)
    if version is None:  # pragma: no cover – verlangt wird nur, was eine Version hat
        raise ProofError("Die Vorlage hat noch keine Version.")
    return Proof(
        person=person,
        version=version,
        issued_on=issued_on,
        valid_until=valid_until(template, issued_on),
        filename=filename,
        status=ProofStatus.SUBMITTED,
        submitted_at=timezone.now(),
    )


def _store(proof: Proof, upload: Any, save: Any) -> Proof:
    """Erst die Datei schreiben, dann kurz die Datenbank: keine lange Schreibtransaktion. Scheitert das Speichern,
    verschwindet die Datei wieder."""
    if upload is not None:
        proof.attachment.save(proof.filename, upload, save=False)
    try:
        with transaction.atomic():
            # Noch einmal in der Transaktion: Seit der Vorprüfung kann ein anderer Nachweis dazugekommen sein.
            _require_none_pending(proof.person, proof.version.template)
            save(proof)
    except Exception:
        if proof.attachment:
            proof.attachment.delete(save=False)
        raise
    return proof


def submit(
    person: Person, template: Template, issued_on: date, upload: Any, by: Any, today: date | None = None
) -> Proof:
    """Nachweis einreichen (Person bzw. Vertreter); beim Führungszeugnis die Meldung „zur Einsicht vorgelegt“."""
    if not declarations.can_answer(by, person):
        raise PermissionDenied
    proof = _prepare(person, template, issued_on, upload, today or timezone.localdate())
    proof.submitted_by_name = str(people_rights.person_of(by))

    def save(row: Proof) -> None:
        row.save()
        verb = "zur Einsicht vorgelegt" if is_police(row.version.template) else "eingereicht"
        _log("proof_submit", verb, row, by)

    return _store(proof, upload, save)


def record(
    person: Person,
    template: Template,
    issued_on: date,
    upload: Any,
    by: Any,
    today: date | None = None,
    *,
    seen_on: date | None = None,
    no_entry: bool = False,
) -> Proof:
    """Nachweis direkt erfassen (Prüfer); zählt als dessen Prüfung. Beim Führungszeugnis mit „eingesehen am“ und
    der Bestätigung ``no_entry`` („kein einschlägiger Eintrag“)."""
    if not rights.can_record(by, template, person):
        raise PermissionDenied
    today = today or timezone.localdate()
    proof = _prepare(person, template, issued_on, upload, today)
    police = is_police(proof.version.template)
    if police:
        _check_note(seen_on, no_entry, issued_on, today)
        proof.police_seen_on = seen_on
    proof.submitted_by_name = str(people_rights.person_of(by))

    def save(row: Proof) -> None:
        row.save()
        _log("proof_record", "direkt erfasst", row, by)
        _add_review(row, by)
        if row.version.template.four_eyes:
            _log("proof_review", "zum ersten Mal geprüft (1 von 2 Prüfungen)", row, by)
        else:
            _finish(row, by, seen_on if police else None)

    return _store(proof, upload, save)


# Prüfen


def _check_note(seen_on: date | None, no_entry: bool, issued_on: date, today: date) -> None:
    """Vermerk des Führungszeugnisses: eingesehen am … · kein einschlägiger Eintrag."""
    if no_entry is not True:
        raise ProofError("Bestätige, dass kein einschlägiger Eintrag vorliegt.")
    if seen_on is None:
        raise ProofError("Gib an, wann du das Führungszeugnis eingesehen hast.")
    if seen_on > today:
        raise ProofError("Das Datum der Einsicht liegt in der Zukunft.")
    if seen_on < issued_on:
        raise ProofError("Das Führungszeugnis kann nicht vor seiner Ausstellung eingesehen worden sein.")


def _add_review(proof: Proof, by: Any) -> ProofReview:
    try:
        with transaction.atomic():
            return ProofReview.objects.create(
                proof=proof,
                reviewer=by,
                reviewer_name=str(people_rights.person_of(by)),
                reviewed_at=timezone.now(),
                self_review=people_rights.is_self_approval(by, proof.person),
            )
    except IntegrityError:
        raise ProofError(f"Du hast diesen Nachweis schon geprüft. {SECOND_PERSON}") from None


def _finish(proof: Proof, by: Any, seen_on: date | None) -> None:
    """Annehmen, nur wenn er noch eingereicht ist (doppelter Klick). Beim Führungszeugnis fallen ältere angenommene
    Vermerke der Person weg."""
    changed = Proof.objects.filter(pk=proof.pk, status=ProofStatus.SUBMITTED).update(
        status=ProofStatus.ACCEPTED, police_seen_on=seen_on
    )
    if not changed:
        raise ProofError("Der Nachweis ist schon geprüft.")
    proof.status, proof.police_seen_on = ProofStatus.ACCEPTED, seen_on
    template = proof.version.template
    if is_police(template):
        seen = f", eingesehen am {seen_on:%d.%m.%Y}" if seen_on else ""
        _log("proof_accept", f"bestätigt (kein einschlägiger Eintrag{seen})", proof, by)
        older = Proof.objects.filter(
            person=proof.person, version__template__feature=Feature.POLICE_CERTIFICATE, status=ProofStatus.ACCEPTED
        ).exclude(pk=proof.pk)
        for row in older:
            _log("proof_delete", "durch den neuen Vermerk ersetzt und gelöscht", row, by)
            row.delete()
    else:
        _log("proof_accept", "angenommen", proof, by)


def review_state(proof: Proof) -> tuple[int, int]:
    """(Prüfungen bisher, nötige Prüfungen)."""
    return len(proof.reviews.all()), needed_reviews(proof.version.template)


def _open_reviews(proof: Proof, by: Any, *, finishing: bool = False) -> list[ProofReview]:
    """Bisherige Prüfungen eines noch eingereichten Nachweises; wer schon geprüft hat, entscheidet nicht noch einmal
    (weder annehmen noch ablehnen). Ausnahme ``finishing``: Reichen die vorhandenen Prüfungen inzwischen aus
    (Vier-Augen-Prinzip abgeschaltet), darf auch wer geprüft hat abschließen."""
    current = Proof.objects.filter(pk=proof.pk, status=ProofStatus.SUBMITTED).first()
    if current is None:
        raise ProofError("Der Nachweis ist schon geprüft.")
    done = list(current.reviews.all())
    enough = finishing and len(done) >= needed_reviews(proof.version.template)
    if not enough and any(review.reviewer_id == by.pk for review in done):
        raise ProofError(f"Du hast diesen Nachweis schon geprüft. {SECOND_PERSON}")
    return done


@transaction.atomic
def accept(
    proof: Proof, by: Any, seen_on: date | None = None, today: date | None = None, *, no_entry: bool = False
) -> None:
    """Annehmen; beim Vier-Augen-Prinzip erst mit der Prüfung einer zweiten Person. Die eigene Prüfung (eigene oder
    vertretene Person) zählt nie als zweite. Beim Führungszeugnis mit „eingesehen am“ und ``no_entry``."""
    if not rights.can_review(by, proof):
        raise PermissionDenied
    today = today or timezone.localdate()
    template = proof.version.template
    police = is_police(template)
    if police:
        _check_note(seen_on, no_entry, proof.issued_on, today)
    done = _open_reviews(proof, by, finishing=True)
    again = any(review.reviewer_id == by.pk for review in done)  # nur, wenn die Prüfungen schon reichen
    if not again:
        if done and people_rights.is_self_approval(by, proof.person):
            raise ProofError(f"Die eigene Prüfung zählt nicht als zweite. {SECOND_PERSON}")
        _add_review(proof, by)
    if again or len(done) + 1 >= needed_reviews(template):
        _finish(proof, by, seen_on if police else None)
    else:
        if police and seen_on:
            Proof.objects.filter(pk=proof.pk).update(police_seen_on=seen_on)
            proof.police_seen_on = seen_on
        _log("proof_review", "zum ersten Mal geprüft (1 von 2 Prüfungen)", proof, by)


@transaction.atomic
def reject(proof: Proof, by: Any, reason: str) -> None:
    """Ablehnen mit Begründung (nicht beim Führungszeugnis, dort ``police_decline``). Die Begründung sieht die
    Person; ins Protokoll kommt sie nicht."""
    if not rights.can_review(by, proof):
        raise PermissionDenied
    if is_police(proof.version.template):
        raise ProofError("Ein Führungszeugnis wird nicht abgelehnt, sondern nicht bestätigt.")
    reason = str(reason or "").strip()
    if not reason:
        raise ProofError("Gib eine Begründung an.")
    _open_reviews(proof, by)
    now = timezone.now()
    changed = Proof.objects.filter(pk=proof.pk, status=ProofStatus.SUBMITTED).update(
        status=ProofStatus.REJECTED, reject_reason=reason, rejected_at=now
    )
    if not changed:
        raise ProofError("Der Nachweis ist schon geprüft.")
    proof.status, proof.reject_reason, proof.rejected_at = ProofStatus.REJECTED, reason, now
    _log("proof_reject", "abgelehnt", proof, by)
    notices.proof_rejected(proof)


@transaction.atomic
def police_decline(proof: Proof, by: Any) -> None:
    """Führungszeugnis nicht bestätigen: Meldung löschen, ohne Grund; die Person bzw. ihre Vertreter bekommen einen
    festen Text."""
    if not rights.can_review(by, proof):
        raise PermissionDenied
    template, person = proof.version.template, proof.person
    if not is_police(template):
        raise ProofError("Nur ein Führungszeugnis wird nicht bestätigt; andere Nachweise lehnst du ab.")
    _open_reviews(proof, by)
    deleted, _ = Proof.objects.filter(pk=proof.pk, status=ProofStatus.SUBMITTED).delete()
    if not deleted:
        raise ProofError("Der Nachweis ist schon geprüft.")
    audit.log(
        Area.COMPLIANCE,
        "police_decline",
        f"{person}: Führungszeugnis „{template}“ nicht bestätigt",
        actor=by,
        person_id=person.pk,
    )
    url = reverse("compliance_my_records")
    for user in declarations.answerers(person):
        notify(
            user,
            key=f"compliance:police_decline:{proof.pk}:{user.pk}",
            kind="compliance",
            title=f"Führungszeugnis: {person}",
            body=POLICE_DECLINED,
            url=url,
        )


def _log(action: str, verb: str, proof: Proof, by: Any) -> None:
    version = proof.version
    audit.log(
        Area.COMPLIANCE,
        action,
        f"{proof.person}: Nachweis „{version.template}“ (Version {version.number}) {verb}",
        actor=by,
        person_id=proof.person_id,
    )


# Datei


def remove_file(sender: Any, instance: Proof, **kwargs: Any) -> None:
    """``post_delete``: Datei nach dem Commit entfernen (bei Abbruch bleibt sie)."""
    if not instance.attachment:
        return
    name, storage = instance.attachment.name, instance.attachment.storage
    transaction.on_commit(lambda: storage.delete(name), robust=True)


def response(proof: Proof) -> FileResponse:
    """Datei ausliefern (``events.attachments.file_response``): PDF und Bilder im Browser. Ohne Datei 404."""
    return file_response(proof.attachment, proof.filename)


# Prüfliste


@dataclass(frozen=True)
class ReviewItem:
    proof: Proof
    reviews: int
    needed: int
    reviewed_by_me: bool


def _with_reviews(rows: QuerySet[Proof]) -> QuerySet[Proof]:
    return rows.select_related("person", "version__template__department").prefetch_related(
        Prefetch("reviews", queryset=ProofReview.objects.order_by("reviewed_at", "pk"))
    )


def review_organizers(user: Any) -> list[Department | None]:
    """Veranstalter, deren Nachweise der Benutzer prüft (``ReviewScope``: Vereinsleiter den Verein und alle aktiven
    Abteilungen, dazu deaktivierte mit offenen Nachweisen aus der Zeit davor – sonst fände sie niemand; Abteilungsleiter
    ihre aktiven Abteilungen); leer ohne Prüfrecht. Für die Prüfliste (Segment, Filter „Abteilung“) und „Zu tun“."""
    if not rights.reviews_any(user):
        return []
    scope = rights.ReviewScope.of(user)
    if scope is None:
        return []
    if scope.club_head:
        waiting = Proof.objects.filter(
            status=ProofStatus.SUBMITTED,
            version__template__is_active=True,
            version__template__department=OuterRef("pk"),
        )
        departments = Department.objects.filter(Q(is_active=True) | Exists(waiting)).order_by("position", "name")
        return [None, *departments]
    return list(Department.objects.filter(pk__in=scope.led, is_active=True).order_by("position", "name"))


def review_list(user: Any, today: date | None = None, *, department: Department | None = None) -> list[ReviewItem]:
    """Eingereichte Nachweise aktiver Vorlagen, die der Benutzer prüft; feste Zahl Abfragen. ``department``: nur die
    Nachweise einer Abteilung – zu ihren Vorlagen und zu Vereinsvorlagen, wenn die Person dort Übungsleiter ist."""
    scope = rights.ReviewScope.of(user)
    if scope is None or not scope.any:
        return []
    rows = list(
        _with_reviews(
            Proof.objects.filter(status=ProofStatus.SUBMITTED, version__template__is_active=True).order_by(
                "submitted_at", "pk"
            )
        )
    )
    loaded: dict[int, set[int | None]] = {}
    club_rows = any(row.version.template.department_id is None for row in rows)
    if club_rows and (not scope.club_head or department is not None):
        loaded = audience.organizers_of(today or timezone.localdate(), {row.person_id for row in rows})
    if department is not None:
        rows = [
            row
            for row in rows
            if row.version.template.department_id == department.pk
            or (row.version.template.department_id is None and department.pk in loaded.get(row.person_id, set()))
        ]
    items = []
    for row in rows:
        if scope.allows(row.version.template, row.person_id, rights.organizers_in(loaded, row.person_id)):
            done = row.reviews.all()
            needed = needed_reviews(row.version.template)
            # „Schon geprüft“ nur, solange es eine zweite Person braucht.
            waiting = len(done) < needed and any(r.reviewer_id == user.pk for r in done)
            items.append(ReviewItem(row, len(done), needed, waiting))
    return items


def proofs_of(person: Person, template: Template) -> list[Proof]:
    return list(_with_reviews(Proof.objects.filter(person=person, version__template=template)))


# Auskunft


def export_person(person: Any) -> list[dict[str, Any]]:
    """Nachweise mit Prüfungen, ohne Dateiinhalt (nur der Dateiname). Beim Führungszeugnis „eingesehen am“, ohne
    Datei und Ablehnungsgrund."""
    rows = _with_reviews(Proof.objects.filter(person=person)).order_by("submitted_at", "pk")
    exported = []
    for row in rows:
        entry: dict[str, Any] = {
            "Vorlage": row.version.template.name,
            "Version": row.version.number,
            "Stand": row.get_status_display(),
            "Ausgestellt am": row.issued_on.isoformat(),
            "Gültig bis": row.valid_until.isoformat() if row.valid_until else None,
            "Eingereicht am": timezone.localtime(row.submitted_at).isoformat(),
            "Eingereicht von": row.submitted_by_name,
        }
        if is_police(row.version.template):
            entry["Eingesehen am"] = row.police_seen_on.isoformat() if row.police_seen_on else None
        else:
            entry["Datei"] = row.filename
            entry["Ablehnungsgrund"] = row.reject_reason
            entry["Abgelehnt am"] = timezone.localtime(row.rejected_at).isoformat() if row.rejected_at else None
        entry["Prüfungen"] = [
            {"Von": review.reviewer_name, "Am": timezone.localtime(review.reviewed_at).isoformat()}
            for review in row.reviews.all()
        ]
        exported.append(entry)
    return exported
