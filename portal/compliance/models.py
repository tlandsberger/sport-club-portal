"""Erklärungen und Nachweise (Etappe 4a): Vorlagen mit nummerierten Versionen. Antworten verweisen auf die Version
(``PROTECT``), kein Text wird kopiert. Einwilligungen folgen in 4b."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q


class Kind(models.TextChoices):
    DECLARATION = "declaration", "Erklärung"
    CONSENT = "consent", "Einwilligung"
    PROOF = "proof", "Nachweis"


class Feature(models.TextChoices):
    """Nur im Code bekanntes Merkmal; höchstens eine aktive Vorlage je Merkmal und Veranstalter."""

    NONE = "", "kein Merkmal"
    POLICE_CERTIFICATE = "police_certificate", "Führungszeugnis"
    TRAINER_ALLOWANCE = "trainer_allowance", "Übungsleiterpauschale"


class Cycle(models.TextChoices):
    ONCE = "once", "einmalig"
    YEARLY = "yearly", "je Kalenderjahr"


class Audience(models.TextChoices):
    TRAINERS = "trainers", "Übungsleiter"
    CLUB_MEMBERS = "club_members", "Vereinsmitglieder"
    DEPARTMENT_MEMBERS = "department_members", "Abteilungsmitglieder"
    GUESTS = "guests", "Gäste"


class TrainerActivity(models.Model):
    """Zuletzt Übungsleiter am (``audience.record_activity``); Rollen werden beim Entziehen gelöscht."""

    person = models.OneToOneField(
        "people.Person", on_delete=models.CASCADE, related_name="trainer_activity", verbose_name="Person"
    )
    last_active_on = models.DateField("Zuletzt Übungsleiter am")

    class Meta:
        ordering = ["-last_active_on", "pk"]
        verbose_name = "Tätigkeit als Übungsleiter"
        verbose_name_plural = "Tätigkeiten als Übungsleiter"

    def __str__(self) -> str:
        return f"{self.person} – {self.last_active_on:%d.%m.%Y}"


class Template(models.Model):
    """Vorlage eines Veranstalters (Abteilung, leer = Verein). Regeln und Änderungen nur über ``catalog``."""

    department = models.ForeignKey(
        "club.Department",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="compliance_templates",
        verbose_name="Veranstalter",
    )
    kind = models.CharField("Art", max_length=20, choices=Kind)
    name = models.CharField("Name", max_length=120)
    is_active = models.BooleanField("Aktiv", default=True)
    audience = models.JSONField("Zielgruppe", default=list)
    feature = models.CharField("Merkmal", max_length=30, choices=Feature, blank=True, default=Feature.NONE)
    cycle = models.CharField("Turnus", max_length=10, choices=Cycle, blank=True)
    validity_months = models.PositiveSmallIntegerField("Gültigkeit in Monaten", null=True, blank=True)
    allows_attachment = models.BooleanField("Anhang erlaubt", default=False)
    four_eyes = models.BooleanField("Vier-Augen-Prinzip", default=False)
    reminder_days = models.PositiveSmallIntegerField("Erinnerungsvorlauf in Tagen", default=30)
    # Höchste je vergebene Versionsnummer: Nummern gelöschter Versionen kehren nicht wieder.
    last_version_number = models.PositiveIntegerField("Letzte Versionsnummer", default=0, editable=False)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["kind", "name", "pk"]
        verbose_name = "Vorlage"
        verbose_name_plural = "Vorlagen"
        constraints = [
            models.UniqueConstraint(
                fields=["department", "feature"],
                condition=Q(is_active=True) & ~Q(feature=""),
                name="unique_active_feature_department",
            ),
            models.UniqueConstraint(
                fields=["feature"],
                condition=Q(is_active=True, department__isnull=True) & ~Q(feature=""),
                name="unique_active_feature_club",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Channel(models.TextChoices):
    PORTAL = "portal", "im Portal"
    PAPER = "paper", "auf Papier"
    GUEST_PAGE = "guest_page", "auf der Gast-Seite"


class TemplateVersion(models.Model):
    """Text einer Vorlage. Mit mindestens einer Antwort unveränderlich und nicht löschbar (``catalog``)."""

    template = models.ForeignKey(Template, on_delete=models.PROTECT, related_name="versions", verbose_name="Vorlage")
    number = models.PositiveIntegerField("Nummer")
    text = models.TextField("Text")
    content_changed = models.BooleanField("Inhalt geändert", default=False)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Angelegt von",
    )

    class Meta:
        ordering = ["template", "-number"]
        verbose_name = "Version"
        verbose_name_plural = "Versionen"
        constraints = [models.UniqueConstraint(fields=["template", "number"], name="unique_template_version")]

    def __str__(self) -> str:
        return f"{self.template} – Version {self.number}"


class Declaration(models.Model):
    """Abgegebene Erklärung zu einer Version; nie geändert, nur durch Leiter gelöscht (``declarations``). Bei Papier
    ist offen, wer unterschrieben hat, darum steht dort nur, wer sie erfasst hat."""

    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="declarations", verbose_name="Person"
    )
    version = models.ForeignKey(
        TemplateVersion, on_delete=models.PROTECT, related_name="declarations", verbose_name="Version"
    )
    year = models.PositiveSmallIntegerField("Bezugsjahr", null=True, blank=True)
    given_at = models.DateTimeField("Abgegeben am")
    given_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Abgegeben von",
    )
    given_by_name = models.CharField("Abgegeben von (Name)", max_length=200, blank=True)
    channel = models.CharField("Weg", max_length=20, choices=Channel, default=Channel.PORTAL)
    recorded_by_name = models.CharField("Erfasst von (Name)", max_length=200, blank=True)

    class Meta:
        ordering = ["-given_at", "-pk"]
        verbose_name = "Erklärung"
        verbose_name_plural = "Erklärungen"
        # Je Version und Bezugsjahr einmal; „einmalig“ hat kein Jahr, und NULL zählt in SQLite nicht als gleich.
        constraints = [
            models.UniqueConstraint(
                fields=["person", "version"], condition=Q(year__isnull=True), name="unique_declaration_once"
            ),
            models.UniqueConstraint(
                fields=["person", "version", "year"],
                condition=Q(year__isnull=False),
                name="unique_declaration_year",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.person} – {self.version}"
