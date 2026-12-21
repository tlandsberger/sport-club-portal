"""Mail-Backend des Portals: entscheidet bei jedem Versand, wohin die Mail geht (Einstellungen unter „Verein“)."""

from __future__ import annotations

import logging
import smtplib
from collections.abc import Sequence
from typing import Any

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.backends.console import EmailBackend as ConsoleBackend
from django.core.mail.backends.filebased import EmailBackend as FileBackend
from django.core.mail.backends.smtp import EmailBackend as SmtpBackend

from .models import MailSecurity, MailSettings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT = 20
BACKEND_ALIAS = "portal"  # sonst gelten die veralteten EMAIL_*-Einstellungen von Django


def smtp_backend(cfg: MailSettings, *, fail_silently: bool = False) -> SmtpBackend:
    return SmtpBackend(
        alias=BACKEND_ALIAS,
        host=cfg.host,
        port=cfg.port,
        username=cfg.username or None,
        password=cfg.get_password() or None,
        use_tls=cfg.security == MailSecurity.STARTTLS,
        use_ssl=cfg.security == MailSecurity.SSL,
        timeout=SMTP_TIMEOUT,
        fail_silently=fail_silently,
    )


class PortalEmailBackend(BaseEmailBackend):
    """Reihenfolge: ``TEST_MAIL_DIR`` (Dateien), konfigurierter SMTP-Server, im Entwicklungsmodus die Konsole,
    sonst wird die Mail verworfen und im Log vermerkt."""

    def __init__(self, fail_silently: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fail_silently = fail_silently

    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        if not email_messages:
            return 0
        if settings.TEST_MAIL_DIR:
            return FileBackend(
                alias=BACKEND_ALIAS, file_path=str(settings.TEST_MAIL_DIR), fail_silently=self.fail_silently
            ).send_messages(email_messages)
        cfg = MailSettings.load()
        if cfg.is_configured:
            # ``ValueError`` (auch ``UnicodeError``): Zeichen in Zugangsdaten oder Servername, die SMTP nicht kodiert.
            # Transportfehler werfen wir nie: Der tägliche Versand darf keinen Request und keine weiteren
            # Empfänger abbrechen. Die Testmail nutzt ``smtp_backend`` direkt und sieht den Fehler.
            try:
                return smtp_backend(cfg, fail_silently=False).send_messages(email_messages)
            except smtplib.SMTPException, OSError, ValueError:
                for message in email_messages:
                    logger.exception(
                        "Mail-Versand fehlgeschlagen: %r an %s", message.subject, ", ".join(message.recipients())
                    )
                return 0
        if settings.DEBUG:
            return ConsoleBackend(alias=BACKEND_ALIAS, fail_silently=self.fail_silently).send_messages(email_messages)
        for message in email_messages:
            logger.warning(
                "Mail-Versand nicht eingerichtet, Mail verworfen: %r an %s",
                message.subject,
                ", ".join(message.recipients()),
            )
        return 0
