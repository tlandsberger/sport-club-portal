"""Abteilungen (Einspartenverein mit genau einer aktiven Abteilung oder Mehrspartenverein) und Absender der Mails."""

from __future__ import annotations

import hmac
import smtplib
from collections.abc import Callable
from email.utils import formataddr, parseaddr
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMessage
from django.db.models import Count, Q, QuerySet

from portal.core import audit, restart, secret_key
from portal.core.models import Area

from .mail import smtp_backend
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


_deactivation_checks: list[Callable[[Department], list[str]]] = []


def register_deactivation_check(check: Callable[[Department], list[str]]) -> None:
    """Fach-Apps melden (in ``AppConfig.ready``), was gegen das Deaktivieren einer Abteilung spricht."""
    if check not in _deactivation_checks:
        _deactivation_checks.append(check)


def deactivation_error(department: Department) -> str:
    """Warum sich die Abteilung nicht deaktivieren lässt, leer = nichts spricht dagegen."""
    reasons = [reason for check in _deactivation_checks for reason in check(department)]
    return f"Die Abteilung lässt sich noch nicht deaktivieren. {' '.join(reasons)}" if reasons else ""


_club_warnings: list[Callable[[], list[str]]] = []


def register_club_warning(provider: Callable[[], list[str]]) -> None:
    """Fach-Apps melden (in ``AppConfig.ready``) Warnungen für die Seite „Verein“ an (z. B. Abrechnungen, die niemand
    freigeben darf); doppeltes Anmelden zählt einmal."""
    if provider not in _club_warnings:
        _club_warnings.append(provider)


def club_warnings() -> list[str]:
    """Warnungen der Fach-Apps für die Seite „Verein“."""
    return [warning for provider in _club_warnings for warning in provider()]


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


MAIL_PASSWORD_UNREADABLE = "Das gespeicherte Passwort lässt sich nicht mehr lesen. Bitte gib es neu ein."  # noqa: S105
MAIL_FIELDS = ("host", "port", "security", "username", "from_address")


def mail_needs_setup() -> bool:
    """Der Mail-Versand ist weder eingerichtet noch durch ``TEST_MAIL_DIR`` ersetzt (Hinweis für
    Vereinsadministratoren)."""
    return not settings.TEST_MAIL_DIR and not MailSettings.load().is_configured


def mail_password_unreadable() -> bool:
    """Das gespeicherte Passwort lässt sich nicht entschlüsseln (z. B. nach Wechsel des Geheimschlüssels)."""
    return not settings.TEST_MAIL_DIR and MailSettings.load().get_password() is None


MAIL_NOT_SENT_WARNING = (
    "Die Einladung ging nicht per Mail raus, weil der Mail-Versand noch nicht eingerichtet ist. "
    "Gib den Einladungslink selbst weiter."
)


def save_mail_settings(cfg: MailSettings, data: dict[str, Any], password: str, by: Any) -> None:
    """Mail-Einstellungen speichern und protokollieren. Ein leeres ``password`` behält das bisherige; das Protokoll
    nennt das Passwort nur als „geändert“."""
    before = audit.snapshot(cfg, MAIL_FIELDS)
    for name in MAIL_FIELDS:
        setattr(cfg, name, data[name])
    if password:
        cfg.set_password(password)
    cfg.save()
    changes = audit.diff(before, audit.snapshot(cfg, MAIL_FIELDS), audit.labels_for(MailSettings, MAIL_FIELDS))
    if not changes and not password:
        return
    summary = "Mail-Versand geändert, Passwort geändert" if password else "Mail-Versand geändert"
    audit.log(Area.CLUB, "mail_settings", summary, actor=by, changes=changes)


def send_test_mail(to: str) -> str | None:
    """Testmail über den eingestellten Server. ``None``: gesendet, sonst die Fehlermeldung des Servers. Nutzt
    ``smtp_backend`` direkt, damit ``TEST_MAIL_DIR`` und die Konsole hier nicht greifen."""
    cfg = MailSettings.load()
    if not cfg.is_configured:
        return (
            MAIL_PASSWORD_UNREADABLE if cfg.get_password() is None else "Der Mail-Versand ist noch nicht eingerichtet."
        )
    message = EmailMessage(
        "Testmail vom Portal",
        "Diese Mail zeigt, dass der Mail-Versand des Portals funktioniert.",
        mail_sender(),
        [to],
    )
    try:
        smtp_backend(cfg).send_messages([message])
    except UnicodeError as error:
        return (
            "Benutzername, Passwort oder Server enthalten Zeichen, die der Mail-Server nicht annimmt (nur ASCII). "
            f"{error}"
        )
    except (smtplib.SMTPException, OSError, ValueError) as error:
        return str(error) or error.__class__.__name__
    return None


# Geheimschlüssel (Seite „Verein“ → „Schlüssel“, Spec 2026-12-23). Der Schlüssel erscheint nie in Protokoll,
# Seite oder Meldung; nur der Export gibt ihn heraus.

SECRET_KEY_SOURCES = {
    "file": "Datei im Datenverzeichnis",
    "env": "Umgebungsvariable PORTAL_SECRET_KEY",
    "debug": "Entwicklungsmodus",
}


def secret_key_source() -> str:
    """Woher der geladene Schlüssel kommt: ``"file"``, ``"env"`` oder ``"debug"``."""
    return str(settings.SECRET_KEY_SOURCE)


def secret_key_manageable() -> bool:
    """Export und Import nur, wenn der Schlüssel aus der Datei kommt; eine Variable hat immer Vorrang."""
    return secret_key_source() == "file"


def secret_key_pending() -> bool:
    """In der Datei liegt ein anderer Schlüssel als der geladene: Er gilt erst nach dem nächsten Neustart."""
    if not secret_key_manageable():
        return False
    try:
        stored = settings.SECRET_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError, UnicodeDecodeError:
        return False
    return not hmac.compare_digest(stored.encode(), str(settings.SECRET_KEY).encode())


def secret_key_exportable() -> bool:
    """Export nur aus der Datei und nur, solange sie dem geladenen Schlüssel entspricht: Nach einem Import gilt bis zum
    Neustart noch der alte, ein Export wäre zweideutig (Ruling R4)."""
    return secret_key_manageable() and not secret_key_pending()


def export_secret_key(by: Any) -> str:
    """Den geladenen Schlüssel für den Download herausgeben und das protokollieren (ohne den Schlüssel)."""
    if not secret_key_exportable():
        raise PermissionDenied("Der Schlüssel lässt sich gerade nicht exportieren.")
    audit.log(Area.CLUB, "secret_key_export", "Geheimschlüssel exportiert", actor=by)
    return str(settings.SECRET_KEY)


def import_secret_key(value: str, by: Any) -> None:
    """Den Schlüssel prüfen und atomar in die Datei schreiben (bisherige als ``secret_key.bak``); gilt nach dem
    Neustart. ``ValueError`` bei einem ungültigen Wert, ``OSError``, wenn die Datei nicht geschrieben werden kann."""
    if not secret_key_manageable():
        raise PermissionDenied("Der Schlüssel kommt nicht aus der Datei.")
    secret_key.replace(settings.SECRET_KEY_FILE, value)
    summary = (
        "Geheimschlüssel importiert (gilt nach Neustart)"
        if secret_key_pending()
        else "Geheimschlüssel importiert (gilt bereits)"
    )
    audit.log(Area.CLUB, "secret_key_import", summary, actor=by)


def restart_after_import(by: Any) -> bool:
    """Das Portal neu starten, damit der importierte Schlüssel gilt (nur unter Gunicorn und nur, wenn er sich wirklich
    ändert). Falsch: kein Neustart angefordert."""
    if not secret_key_pending() or not restart.request_restart():
        return False
    audit.log(Area.CLUB, "portal_restart", "Neustart nach Import des Geheimschlüssels angefordert", actor=by)
    return True
