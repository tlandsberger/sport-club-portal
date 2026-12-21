"""Anpassungen an django-allauth."""

from __future__ import annotations

from typing import Any

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context as allauth_context
from django.http import HttpRequest
from django.urls import reverse

from portal.club.models import Club
from portal.club.services import mail_sender

from . import services


class PortalAccountAdapter(DefaultAccountAdapter):
    def get_from_email(self) -> str:
        # Absendername des Vereins (Einstellung „Absendername für E-Mails“)
        return mail_sender()

    def send_mail(self, template_prefix: str, email: str, context: dict[str, Any]) -> None:
        # Name, Kontakt und Fußzeile des Vereins auch dann, wenn die Mail ohne Request entsteht
        context = {"club": Club.load(), **context}
        if allauth_context.request is None:
            # Ohne Anfrage (z. B. aus einem Job) gibt es keine Website für allauth; unsere Vorlagen brauchen sie nicht.
            self.render_mail(template_prefix, email, {"email": email, **context}).send()
            return
        super().send_mail(template_prefix, email, context)

    def send_notification_mail(self, template_prefix: str, user: Any, context: Any = None, email: Any = None) -> None:
        # Sicherheitsmails (Passwort, Passkey …) gehen immer per Mail – nur nicht während der Einrichtung nach der
        # Einladung: Da legt die Person ihre Anmeldewege gerade selbst an.
        request = getattr(self, "request", None)
        session = getattr(request, "session", None)
        if session is not None and session.get(services.SETUP_SESSION_KEY):
            return
        super().send_notification_mail(template_prefix, user, context, email)

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        # Benutzer entstehen nur über Einladungen aus dem Portal.
        return False

    def get_login_stages(self) -> list[str]:
        # Passkey, Passwort und Mail-Code sind gleichwertige Anmeldewege: Ein vorhandener Passkey wird nicht
        # als zweiter Faktor erzwungen, sonst käme man mit Passwort oder Code nicht mehr ohne Passkey hinein.
        return [stage for stage in super().get_login_stages() if not stage.startswith("allauth.mfa.stages.")]

    def get_password_change_redirect_url(self, request: HttpRequest) -> str:
        # Statt zurück auf „Passwort ändern“: in der Einrichtung zurück zur Übersicht der Anmeldewege, sonst zu
        # „Meine Anmeldung“.
        if request.session.get(services.SETUP_SESSION_KEY):
            return reverse("setup_login")
        return reverse("security")
