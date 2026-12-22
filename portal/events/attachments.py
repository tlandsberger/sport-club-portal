"""Anhänge an Veranstaltungen (Spec 6.12): Prüfen, Speichern, Ausliefern, Löschen.

- **Pflege** (``add``, ``set_public``, ``delete``): Leitung und Administration des Veranstalters
  (``rights.can_manage_events``, geprüft in den Views), jeweils protokolliert.
- **Sehen:** Benutzer, die einen Termin der Veranstaltung sehen oder sie verwalten (``can_view``). Gäste nur Anhänge
  „Für Gäste sichtbar“ bei „Gäste willkommen“: über ihren Gast-Schlüssel bei Veranstaltungen mit eigener, nicht
  abgemeldeter Teilnahme, oder über den nutzbaren Anmeldelink (``guest_attachment``).
- **Speicher:** ``MEDIA_ROOT/anhaenge/<Veranstaltung>/<Zufall>.<Endung>``. Es gibt keine ``MEDIA_URL``; ausgeliefert
  wird nur über ``response``. Die Datei verschwindet mit dem Datensatz (``post_delete``, auch beim Löschen der
  Veranstaltung oder in der technischen Verwaltung).

Geprüft werden Endung und Größe; der Inhalt nicht. Deshalb kommt der Content-Type aus der Endung, mit ``nosniff`` und
eigener, enger Content-Security-Policy.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import QuerySet
from django.http import FileResponse, Http404

from portal.core import audit
from portal.core.models import Area
from portal.people import rights

from . import guests, visibility
from .models import Event, EventAttachment, GuestProfile, Participation, ParticipationStatus

CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".odt": "application/vnd.oasis.opendocument.text",
}
ALLOWED = set(CONTENT_TYPES)
MAX_BYTES = 10 * 1024 * 1024
NAME_LENGTH = 150
TITLE_LENGTH = 200

# Im Browser angezeigt werden nur PDF und Bilder, alles andere wird heruntergeladen. Die eigene Richtlinie ersetzt die
# des Portals. PDF ohne ``sandbox``: Damit zeigen Browser ihre PDF-Ansicht nicht an.
_CLOSED = "default-src 'none'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'"
_POLICIES = {
    ".pdf": f"{_CLOSED}; object-src 'self'; style-src 'unsafe-inline'",
    ".jpg": f"{_CLOSED}; img-src 'self'; style-src 'unsafe-inline'; sandbox",
    ".jpeg": f"{_CLOSED}; img-src 'self'; style-src 'unsafe-inline'; sandbox",
    ".png": f"{_CLOSED}; img-src 'self'; style-src 'unsafe-inline'; sandbox",
}
_GUEST_STATUSES = (ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST, ParticipationStatus.PENDING)


def _printable(text: str) -> str:
    """Ohne Steuer- und Formatzeichen (Zeilenumbrüche, Nullbytes, Umkehr der Schreibrichtung)."""
    text = unicodedata.normalize("NFC", text)
    return "".join(char for char in text if not unicodedata.category(char).startswith("C"))


def clean_filename(name: str) -> str:
    """Nur der Basisname (auch bei Windows-Pfaden), ohne führende Punkte, höchstens ``NAME_LENGTH`` Zeichen; die
    Endung bleibt beim Kürzen erhalten."""
    name = _printable(str(name or "").replace("\\", "/").rsplit("/", 1)[-1]).strip().lstrip(".").strip()
    suffix = PurePosixPath(name).suffix
    if len(name) > NAME_LENGTH:
        name = name[: max(NAME_LENGTH - len(suffix), 0)] + suffix[:NAME_LENGTH]
    return name


def add(event: Event, upload: Any, title: str, public: bool, by: Any) -> EventAttachment:
    """Datei prüfen und speichern; ohne Bezeichnung zählt der Dateiname. ``ValidationError`` bei falscher Endung,
    leerer oder zu großer Datei."""
    filename = clean_filename(upload.name)
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in ALLOWED:
        raise ValidationError("Erlaubt sind nur PDF, JPG, PNG, DOCX, XLSX und ODT.")
    if not upload.size:
        raise ValidationError("Die Datei ist leer.")
    if upload.size > MAX_BYTES:
        raise ValidationError("Die Datei ist zu groß (höchstens 10 MB).")
    title = _printable(title or "").strip() or PurePosixPath(filename).stem
    attachment = EventAttachment(
        event=event,
        title=title[:TITLE_LENGTH],
        filename=filename,
        size=upload.size,
        public=public,
        uploaded_by=by,
    )
    # Erst die Datei schreiben, dann kurz die Datenbank: keine lange Schreibtransaktion.
    attachment.file.save(filename, upload, save=False)
    try:
        with transaction.atomic():
            attachment.save()
            _log("attachment_add", attachment, "hochgeladen" + (" (für Gäste sichtbar)" if public else ""), by)
    except Exception:
        attachment.file.delete(save=False)
        raise
    return attachment


@transaction.atomic
def set_public(attachment: EventAttachment, public: bool, by: Any) -> None:
    if attachment.public == public:
        return
    attachment.public = public
    attachment.save(update_fields=["public"])
    _log("attachment_change", attachment, "für Gäste freigegeben" if public else "nicht mehr für Gäste sichtbar", by)


@transaction.atomic
def delete(attachment: EventAttachment, by: Any) -> None:
    _log("attachment_delete", attachment, "gelöscht", by)
    attachment.delete()


def _log(action: str, attachment: EventAttachment, verb: str, by: Any) -> None:
    text = f"Anhang „{attachment.title}“ der Veranstaltung „{attachment.event}“ {verb}"
    audit.log(Area.EVENTS, action, text, actor=by)


def remove_file(sender: Any, instance: EventAttachment, **kwargs: Any) -> None:
    """``post_delete``: Datei nach dem Commit entfernen (bei Abbruch bleibt sie)."""
    name, storage = instance.file.name, instance.file.storage
    if name:
        transaction.on_commit(lambda: storage.delete(name), robust=True)


def can_view(user: Any, event: Event) -> bool:
    """Wer die Veranstaltung verwaltet oder einen ihrer Termine sieht; bei deaktivierter Abteilung auch Vereinsleiter
    und -administratoren, die solche Veranstaltungen weiter ansehen (Spec 6.1)."""
    if rights.can_manage_events(user, event.department):
        return True
    if event.department is not None and not event.department.is_active and rights.is_club_manager(user):
        return True
    return visibility.visible_events(user).filter(pk=event.pk).exists()


def guest_attachments(profile: GuestProfile) -> QuerySet[EventAttachment]:
    """Freigegebene Anhänge der Veranstaltungen aktiver Veranstalter, an denen der Gast teilnimmt (auch unbestätigt),
    nur bei Veranstaltern, bei denen er Gast ist, und solange die Gast-Seite gilt (``guests.page_open``)."""
    if not guests.page_open(profile):
        return EventAttachment.objects.none()
    events = (
        Participation.objects.filter(person_id=profile.person_id, status__in=_GUEST_STATUSES)
        .filter(guests.guest_organizer_q(profile.person_id))
        .values("occurrence__event_id")
    )
    return (
        EventAttachment.objects.filter(public=True, event__guests_welcome=True, event_id__in=events)
        .exclude(event__department__is_active=False)
        .select_related("event")
    )


def signup_attachments(event: Event) -> QuerySet[EventAttachment]:
    """Freigegebene Anhänge für den Anmeldelink, solange er nutzbar ist."""
    if guests.signup_problem(event):
        return EventAttachment.objects.none()
    return EventAttachment.objects.filter(public=True, event=event)


def guest_attachment(token: str, pk: int) -> EventAttachment | None:
    """Anhang für einen Gast-Schlüssel oder den Schlüssel des Anmeldelinks, sonst ``None``."""
    profile = guests.profile_for_token(token)
    if profile is not None:
        return guest_attachments(profile).filter(pk=pk).first()
    event = guests.event_for_token(token)
    return signup_attachments(event).filter(pk=pk).first() if event is not None else None


def file_response(field_file: Any, filename: str, *, extra_headers: Mapping[str, str] | None = None) -> FileResponse:
    """Hochgeladene Datei ausliefern (auch für andere Apps): Content-Type aus der Endung von ``filename``, PDF und
    Bilder im Browser mit eigener, enger Richtlinie, alles andere als Download; ``nosniff``, nicht zwischenspeichern.
    Fehlt die Datei, 404."""
    if not field_file:
        raise Http404
    suffix = PurePosixPath(filename).suffix.lower()
    try:
        handle = field_file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    policy = _POLICIES.get(suffix)
    result = FileResponse(
        handle,
        as_attachment=policy is None,
        filename=filename,
        content_type=CONTENT_TYPES.get(suffix, "application/octet-stream"),
    )
    result["Content-Security-Policy"] = policy or f"{_CLOSED}; sandbox"
    result["X-Content-Type-Options"] = "nosniff"
    result["Cache-Control"] = "private, no-store"
    for name, value in (extra_headers or {}).items():
        result[name] = value
    return result


def response(attachment: EventAttachment) -> FileResponse:
    """Datei ausliefern: PDF und Bilder im Browser, sonst als Download. Fehlt die Datei, 404."""
    return file_response(attachment.file, attachment.filename)
