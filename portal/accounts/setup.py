"""Einrichtung des Portals beim ersten Start.

Solange es keinen Benutzer gibt, gilt ein einmaliger Einrichtungscode, der nur im Container-Log steht
(``manage.py setup_code`` beim Start, sonst beim ersten Aufruf der Seite). Wer ihn auf „Portal einrichten“ eingibt,
legt Verein, die eigene Person und den ersten Benutzer an und wird Vereinsadministrator. Danach ist die Seite weg und
der Code ungültig.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.http import HttpRequest
from django.utils import timezone

from portal.club.models import Club
from portal.core import audit
from portal.core.models import Area
from portal.people.models import RoleKind

from . import services
from .models import SetupCode, User

log = logging.getLogger(__name__)

CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_GROUPS = 3
CODE_GROUP_LENGTH = 4
MAX_ATTEMPTS = 5
LOCK_MINUTES = 15

# Sitzungsmerker: Code-Schritt geschafft (Wert: Primärschlüssel des Codes) bzw. Einrichtung abgeschlossen
CODE_OK_SESSION_KEY = "portal_initial_setup_code_ok"
DONE_SESSION_KEY = "portal_initial_setup"


class SetupError(ValueError):
    """Die Einrichtung ist nicht (mehr) möglich; die Meldung ist für Benutzer gedacht."""


def needs_setup() -> bool:
    """Gibt es noch keinen Benutzer? Nur dann ist die Einrichtung offen."""
    return not User.objects.exists()


def _normalise(raw: str) -> str:
    return "".join(raw.split()).replace("-", "").upper()


def _hash(raw: str) -> str:
    return hashlib.sha256(_normalise(raw).encode()).hexdigest()


def new_code() -> str:
    """Neuer Code im Format ``XXXX-XXXX-XXXX``; ein älterer wird ungültig. Gespeichert wird nur die Prüfsumme."""
    chars = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_GROUPS * CODE_GROUP_LENGTH))
    code = "-".join(chars[i : i + CODE_GROUP_LENGTH] for i in range(0, len(chars), CODE_GROUP_LENGTH))
    with transaction.atomic():
        SetupCode.objects.all().delete()
        SetupCode.objects.create(code_hash=_hash(code))
    return code


def log_code(code: str) -> None:
    log.warning("Einrichtungscode für das Portal: %s (gültig bis zum ersten Benutzer)", code)


def issue_code() -> str:
    """Neuen Code erzeugen und ins Log (Container-Log) schreiben."""
    code = new_code()
    log_code(code)
    return code


def ensure_code() -> None:
    """Beim ersten Bedarf: Gibt es noch keinen Code (z. B. Start ohne ``setup_code``), einen erzeugen und loggen."""
    if needs_setup() and not SetupCode.objects.exists():
        issue_code()


def is_locked() -> bool:
    """Ist die Eingabe nach zu vielen Fehlversuchen gerade gesperrt?"""
    current = SetupCode.objects.first()
    return current is not None and current.locked_until is not None and current.locked_until > timezone.now()


def _verify(raw: str) -> SetupCode | None:
    """Prüft den Code; nach ``MAX_ATTEMPTS`` Fehlversuchen ist die Eingabe ``LOCK_MINUTES`` gesperrt.

    Jeder Versuch reserviert vorab einen der Versuche mit einem bedingten UPDATE. So kommen auch parallele Versuche nie
    über die Grenze; ein richtiger Code setzt den Zähler zurück.
    """
    current = SetupCode.objects.first()
    if current is None:
        return None
    now = timezone.now()
    codes = SetupCode.objects.filter(pk=current.pk)
    # Sperre abgelaufen: wieder MAX_ATTEMPTS Versuche
    codes.filter(locked_until__lte=now).update(failed_attempts=0, locked_until=None)
    reserved = codes.filter(locked_until__isnull=True, failed_attempts__lt=MAX_ATTEMPTS).update(
        failed_attempts=F("failed_attempts") + 1
    )
    if not reserved:
        codes.filter(locked_until__isnull=True).update(locked_until=now + timedelta(minutes=LOCK_MINUTES))
        return None
    if hmac.compare_digest(current.code_hash, _hash(raw)):
        codes.update(failed_attempts=0)
        return current
    if codes.filter(locked_until__isnull=True, failed_attempts__gte=MAX_ATTEMPTS).update(
        locked_until=now + timedelta(minutes=LOCK_MINUTES)
    ):
        log.warning("Einrichtungscode nach %s Fehlversuchen für %s Minuten gesperrt", MAX_ATTEMPTS, LOCK_MINUTES)
    return None


def check_code(raw: str) -> bool:
    """Stimmt der Code? Groß-/Kleinschreibung, Leerzeichen und Bindestriche spielen keine Rolle."""
    return _verify(raw) is not None


def accept_code(request: HttpRequest, raw: str) -> bool:
    """Code-Schritt der Seite: Bei richtigem Code merkt sich die Sitzung, welcher Code es war. Wird er ersetzt (z. B.
    Neustart des Containers), gilt der Merker nicht mehr."""
    current = _verify(raw)
    if current is None:
        return False
    request.session[CODE_OK_SESSION_KEY] = current.pk
    return True


def code_accepted(request: HttpRequest) -> bool:
    """Hat diese Sitzung den aktuell gültigen Code eingegeben?"""
    pk = request.session.get(CODE_OK_SESSION_KEY)
    return pk is not None and SetupCode.objects.filter(pk=pk).exists()


def complete(
    request: HttpRequest, *, club_name: str, club_short_name: str, first_name: str, last_name: str, email: str
) -> User:
    """Einrichtung abschließen: Verein benennen, Person mit Rolle Vereinsadministrator und Benutzer anlegen, dann die
    Einrichtungs-Sitzung für Passkey bzw. Passwort öffnen (wie nach einer angenommenen Einladung).

    Als Erstes wird der Code der Sitzung verbraucht. Nur wer dabei genau eine Zeile löscht, macht weiter; so wird bei
    zwei gleichzeitigen Abschlüssen nur einer Vereinsadministrator (SQLite serialisiert das Löschen). Scheitert etwas,
    rollt die Transaktion zurück und der Code gilt weiter.
    """
    from portal.people.services import assign_role, create_person

    with transaction.atomic():
        code_pk = request.session.get(CODE_OK_SESSION_KEY)
        deleted = SetupCode.objects.filter(pk=code_pk).delete()[0] if isinstance(code_pk, int) else 0
        if not needs_setup():
            raise SetupError("Das Portal ist bereits eingerichtet.")
        if deleted != 1:
            raise SetupError("Der Einrichtungscode gilt nicht mehr. Gib bitte den aktuellen Code aus dem Log ein.")
        club = Club.load()
        before = {"Vereinsname": club.name, "Kurzname": club.short_name}
        club.name, club.short_name = club_name.strip(), club_short_name.strip()
        club.save(update_fields=["name", "short_name"])
        email = email.strip().lower()
        person = create_person(
            {"first_name": first_name.strip(), "last_name": last_name.strip(), "email": email},
            None,
            how="Einrichtung des Portals",
        )
        assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
        try:
            invitation = services.invite(person, email, None, send=False)
            user = services.accept(invitation, request)
        except services.InvitationError as error:
            raise SetupError(str(error)) from error
        if user is None:  # pragma: no cover - ein neuer Benutzer hat noch keinen Anmeldeweg
            raise SetupError("Die Einrichtung ist fehlgeschlagen. Versuch es bitte noch einmal.")
        after = {"Vereinsname": club.name, "Kurzname": club.short_name}
        audit.log(
            Area.ACCOUNTS,
            "initial_setup",
            f"Portal eingerichtet, erster Vereinsadministrator {user.email}",
            actor=user,
            person_id=person.pk,
            user_id=user.pk,
            changes={key: [before[key], after[key]] for key in before if before[key] != after[key]} or None,
        )
    request.session.pop(CODE_OK_SESSION_KEY, None)
    request.session[DONE_SESSION_KEY] = True
    log.warning("Portal eingerichtet, erster Vereinsadministrator ist Benutzer %s", user.pk)
    return user
