"""Benutzer (Rolle „Benutzer“ einer Person, 1:1), Einladungen, bekannte Geräte und offene E-Mail-Änderungen.

Name und Kontaktdaten stehen an der Person (``portal.people``); der Benutzer hält nur, was die Anmeldung braucht.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any, ClassVar

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone

from portal.people.models import Person


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def create_user(self, email: str, password: str | None = None, *, person: Person, **extra: Any) -> User:
        if not email:
            raise ValueError("Eine E-Mail-Adresse ist erforderlich.")
        user = self.model(email=self.normalize_email(email).lower(), person=person, **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra: Any) -> User:
        """Für ``createsuperuser``: legt eine Person mit der Rolle Vereinsadministrator und ihren Benutzer an."""
        from portal.people.models import RoleKind
        from portal.people.services import assign_role, create_person

        person = extra.pop("person", None) or create_person(
            {"first_name": "Vereinsadministrator"}, None, how="createsuperuser"
        )
        user = self.create_user(email, password, person=person, **extra)
        assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
        user.refresh_from_db()
        return user


class User(AbstractBaseUser, PermissionsMixin):
    person = models.OneToOneField(Person, on_delete=models.CASCADE, related_name="user", verbose_name="Person")
    email = models.EmailField("E-Mail", unique=True)
    is_active = models.BooleanField("Aktiv", default=True)
    is_staff = models.BooleanField("Zugang zur technischen Verwaltung", default=False)
    date_joined = models.DateTimeField("Angelegt am", default=timezone.now)
    # Für das Aufräumen deaktivierter Benutzer ohne andere Rolle der Person
    deactivated_at = models.DateTimeField("Deaktiviert am", null=True, blank=True)
    deletion_notice_sent_at = models.DateTimeField("Hinweis zur Löschung verschickt", null=True, blank=True)

    objects: ClassVar[UserManager] = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        verbose_name = "Benutzer"
        verbose_name_plural = "Benutzer"
        ordering = ("person__last_name", "person__first_name", "email")

    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        return self.person.display_name or self.email

    def get_full_name(self) -> str:
        return self.display_name

    def get_short_name(self) -> str:
        return self.person.first_name or self.email

    @property
    def greeting(self) -> str:
        """Anrede für Mails und Startseite, z. B. „Hallo Anna“."""
        from .services import greeting

        return greeting(self.person)


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _default_expiry() -> datetime:
    return timezone.now() + timedelta(days=settings.INVITATION_DAYS)


class Invitation(models.Model):
    """Einladung einer Person per Mail. Der Link legt ihren Benutzer an und führt zur Einrichtung der Anmeldewege."""

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="invitations", verbose_name="Person")
    email = models.EmailField("E-Mail")
    token = models.CharField(max_length=64, unique=True, default=_new_token, editable=False)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(default=_default_expiry)
    accepted_at = models.DateTimeField(null=True, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="invitations"
    )

    class Meta:
        verbose_name = "Einladung"
        verbose_name_plural = "Einladungen"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Einladung an {self.email}"

    @property
    def is_valid(self) -> bool:
        return self.accepted_at is None and self.expires_at > timezone.now()

    def renew(self, by: Any = None) -> None:
        """Neuer Link und neue Frist, der alte Link wird ungültig.

        Wer den neuen Link anfordert (``by``, ``None`` nur für das System), gilt ab jetzt als einladende Person: Beim
        Annehmen wird deren Recht geprüft, nicht das der Person, die ursprünglich eingeladen hat."""
        self.token = _new_token()
        self.created_at = timezone.now()
        self.expires_at = _default_expiry()
        self.invited_by = by
        self.save(update_fields=["token", "created_at", "expires_at", "invited_by"])


class KnownDevice(models.Model):
    """Browser, mit dem sich ein Benutzer schon angemeldet hat. Gespeichert wird nur ein Fingerabdruck."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="known_devices")
    fingerprint = models.CharField(max_length=64)
    description = models.CharField("Gerät", max_length=100, blank=True)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Bekanntes Gerät"
        verbose_name_plural = "Bekannte Geräte"
        constraints = [models.UniqueConstraint(fields=["user", "fingerprint"], name="known_device_unique")]

    def __str__(self) -> str:
        return f"{self.user} – {self.description}"


EMAIL_CHANGE_DAYS = 3


def _email_change_expiry() -> datetime:
    return timezone.now() + timedelta(days=EMAIL_CHANGE_DAYS)


class EmailChange(models.Model):
    """Neue E-Mail-Adresse, die noch bestätigt werden muss. Bis dahin gilt die alte. Je Benutzer eine."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_change")
    email = models.EmailField("Neue E-Mail")
    token = models.CharField(max_length=64, unique=True, default=_new_token, editable=False)
    sync_person = models.BooleanField("In die Kontaktdaten der Person übernehmen", default=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(default=_email_change_expiry)

    class Meta:
        verbose_name = "Offene E-Mail-Änderung"
        verbose_name_plural = "Offene E-Mail-Änderungen"

    def __str__(self) -> str:
        return f"{self.user} → {self.email}"

    @property
    def is_valid(self) -> bool:
        return self.expires_at > timezone.now()


class SetupCode(models.Model):
    """Einrichtungscode für den ersten Start (``portal.accounts.setup``). Höchstens ein Datensatz; gespeichert wird nur
    der SHA-256 des normalisierten Codes. Gültig, bis der erste Benutzer existiert."""

    code_hash = models.CharField("Prüfsumme", max_length=64)
    created_at = models.DateTimeField("Erzeugt am", default=timezone.now)
    failed_attempts = models.PositiveIntegerField("Fehlversuche", default=0)
    locked_until = models.DateTimeField("Gesperrt bis", null=True, blank=True)

    class Meta:
        verbose_name = "Einrichtungscode"
        verbose_name_plural = "Einrichtungscodes"

    def __str__(self) -> str:
        return f"Einrichtungscode vom {timezone.localtime(self.created_at):%d.%m.%Y %H:%M}"
