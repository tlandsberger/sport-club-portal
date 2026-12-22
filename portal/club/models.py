"""Verein (Singleton), Abteilungen und Piktogramme. Das Branding liegt im Portal, nie im Code."""

from __future__ import annotations

import base64
import hashlib
from decimal import Decimal
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Pictogram(models.Model):
    name = models.CharField("Name", max_length=100, unique=True)
    image = models.FileField("Bild", upload_to="branding/pictograms/")
    position = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Piktogramm"
        verbose_name_plural = "Piktogramme"

    def __str__(self) -> str:
        return self.name


class Branding(models.Model):
    """Gemeinsame Felder für Verein und Abteilung."""

    display_name = models.CharField("Anzeigename", max_length=200, blank=True)
    logo_light = models.FileField("Logo (hell)", upload_to="branding/", null=True, blank=True)
    logo_dark = models.FileField("Logo (dunkel)", upload_to="branding/", null=True, blank=True)
    colors = models.JSONField("Farben", default=dict, blank=True)
    # Rückwärts: ``pictogram.clubs`` bzw. ``pictogram.departments`` (wer das Piktogramm nutzt)
    pictogram = models.ForeignKey(
        Pictogram,
        verbose_name="Piktogramm",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)ss",
    )

    class Meta:
        abstract = True


class Club(Branding):
    """Der Verein; es gibt genau einen Datensatz (``pk=1``)."""

    name = models.CharField("Name", max_length=200)
    short_name = models.CharField("Kurzname", max_length=50)
    allow_department_branding = models.BooleanField("Abteilungen dürfen ein eigenes Branding haben", default=True)
    welcome_text = models.TextField("Willkommenstext", blank=True)
    mail_sender_name = models.CharField("Absendername für E-Mails", max_length=200, blank=True)
    mail_footer = models.TextField("Fußzeile der E-Mails", blank=True)
    contact_email = models.EmailField("Kontakt-E-Mail", blank=True)
    place = models.CharField("Ort", max_length=200, blank=True)
    website_url = models.URLField("Website", blank=True)
    privacy_url = models.URLField("Datenschutzerklärung", blank=True)
    imprint_url = models.URLField("Impressum", blank=True)
    guest_privacy_text = models.TextField("Datenschutzhinweis für Gäste", blank=True)
    app_icon = models.FileField("App-Icon", upload_to="branding/", null=True, blank=True)
    branding_version = models.PositiveIntegerField("Branding-Version", default=1)
    # Abrechnung (Etappe 3): Frist „Tag des n-ten Folgemonats“ (beide leer = keine Frist), Freibetrag (leer = keine
    # Anzeige).
    billing_deadline_day = models.PositiveSmallIntegerField(
        "Frist für Abrechnungen: Tag", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(28)]
    )
    billing_deadline_months = models.PositiveSmallIntegerField(
        "Frist für Abrechnungen: Folgemonate",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    tax_free_allowance = models.DecimalField(
        "Freibetrag (€ im Jahr)",
        max_digits=9,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        verbose_name = "Verein"
        verbose_name_plural = "Verein"

    def __str__(self) -> str:
        return self.name

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> Club:
        club, _ = cls.objects.get_or_create(pk=1, defaults={"name": "Mein Verein", "short_name": "Verein"})
        return club


class Department(Branding):
    name = models.CharField("Name", max_length=100, unique=True)
    short_name = models.CharField("Kurzname", max_length=50, blank=True)
    position = models.PositiveIntegerField("Reihenfolge", default=0)
    is_active = models.BooleanField("Aktiv", default=True)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "Abteilung"
        verbose_name_plural = "Abteilungen"

    def __str__(self) -> str:
        return self.name


class MailSecurity(models.TextChoices):
    STARTTLS = "starttls", "STARTTLS"
    SSL = "ssl", "SSL/TLS"
    NONE = "none", "Keine"


def _fernet() -> Fernet:
    digest = hashlib.sha256(b"portal-mail-settings:" + str(settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


class MailSettings(models.Model):
    """Mail-Versand des Portals (Singleton, ``pk=1``). Das Passwort liegt verschlüsselt; der Schlüssel stammt aus
    ``PORTAL_SECRET_KEY``."""

    host = models.CharField("Server", max_length=255, blank=True)
    port = models.PositiveIntegerField("Port", default=587)
    security = models.CharField("Verschlüsselung", max_length=10, choices=MailSecurity, default=MailSecurity.STARTTLS)
    username = models.CharField("Benutzername", max_length=255, blank=True)
    password_encrypted = models.TextField("Passwort (verschlüsselt)", blank=True)
    from_address = models.EmailField("Absenderadresse", blank=True)
    updated_at = models.DateTimeField("Geändert", auto_now=True)

    class Meta:
        verbose_name = "Mail-Versand"
        verbose_name_plural = "Mail-Versand"

    def __str__(self) -> str:
        return "Mail-Versand"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> MailSettings:
        return cls.objects.get_or_create(pk=1)[0]

    def set_password(self, raw: str) -> None:
        self.password_encrypted = _fernet().encrypt(raw.encode()).decode() if raw else ""

    def get_password(self) -> str | None:
        """Das Passwort im Klartext, ``""`` wenn keines gesetzt ist, ``None`` wenn es sich nicht entschlüsseln lässt
        (z. B. nach Wechsel von ``PORTAL_SECRET_KEY``)."""
        if not self.password_encrypted:
            return ""
        try:
            return _fernet().decrypt(self.password_encrypted.encode()).decode()
        except InvalidToken:
            return None

    @property
    def is_configured(self) -> bool:
        return bool(self.host and self.from_address) and self.get_password() is not None
