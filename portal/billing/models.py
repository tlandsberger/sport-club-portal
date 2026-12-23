"""Abrechnung der Übungsleiter (Etappe 3). Sätze und Abrechnungen werden mit der Person gelöscht (``CASCADE``,
Etappe 5); bis dahin hält ``portal.privacy.holds`` die Löschung an, solange eine Abrechnung auf Freigabe oder Export
wartet."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class HourlyRate(models.Model):
    """Stundensatz einer Person für eine abrechnungsrelevante Funktion ab einem Tag. Es gilt der Satz mit dem jüngsten
    „gültig ab“ bis zum Termintag (``rates.rate_for``); ändern nur durch einen neuen Satz."""

    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="hourly_rates", verbose_name="Person"
    )
    function = models.ForeignKey(
        "events.EventFunction", on_delete=models.PROTECT, related_name="hourly_rates", verbose_name="Funktion"
    )
    valid_from = models.DateField("Gültig ab")
    amount = models.DecimalField(
        "Betrag", max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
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
        ordering = ["person", "function", "-valid_from"]
        verbose_name = "Stundensatz"
        verbose_name_plural = "Stundensätze"
        constraints = [
            models.UniqueConstraint(fields=["person", "function", "valid_from"], name="unique_hourly_rate"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="hourly_rate_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.person} – {self.function} ab {self.valid_from:%d.%m.%Y}: {self.amount} €"


class ClaimStatus(models.TextChoices):
    SUBMITTED = "submitted", "eingereicht"
    APPROVED = "approved", "freigegeben"
    RETURNED = "returned", "zurückgegeben"


# Eingereicht oder freigegeben: der Monat der Person beim Veranstalter ist gesperrt (Spec 5.2).
LOCKING_STATUSES = (ClaimStatus.SUBMITTED, ClaimStatus.APPROVED)


class SubmittedAs(models.TextChoices):
    SELF = "self", "selbst"
    REPRESENTATIVE = "representative", "Vertreter"


class Claim(models.Model):
    """Abrechnung einer Person für einen Monat bei einem Veranstalter (Abteilung, leer = Verein). Entsteht beim ersten
    Einreichen; ein offener Monat ist kein Datensatz (``services.months_for``). Summen sind Summen der Zeilen."""

    person = models.ForeignKey("people.Person", on_delete=models.CASCADE, related_name="claims", verbose_name="Person")
    department = models.ForeignKey(
        "club.Department",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="claims",
        verbose_name="Veranstalter",
    )
    month = models.DateField("Monat")
    status = models.CharField("Status", max_length=20, choices=ClaimStatus, default=ClaimStatus.SUBMITTED)
    submitted_at = models.DateTimeField("Eingereicht am")
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Eingereicht von",
    )
    submitted_by_name = models.CharField("Eingereicht von (Name)", max_length=200, blank=True)
    submitted_as = models.CharField("Eingereicht als", max_length=20, choices=SubmittedAs, default=SubmittedAs.SELF)
    is_late = models.BooleanField("Verspätet", default=False)
    decided_at = models.DateTimeField("Entschieden am", null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Entschieden von",
    )
    decided_by_name = models.CharField("Entschieden von (Name)", max_length=200, blank=True)
    self_approved = models.BooleanField("Eigene Freigabe", default=False)
    feedback = models.TextField("Rückmeldung", blank=True)
    corrected_from = models.DateField("Ersetzt die Freigabe vom", null=True, blank=True)
    total_minutes = models.PositiveIntegerField("Minuten", default=0)
    total_amount = models.DecimalField("Betrag", max_digits=9, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        ordering = ["-month", "person", "department"]
        verbose_name = "Abrechnung"
        verbose_name_plural = "Abrechnungen"
        constraints = [
            models.UniqueConstraint(
                fields=["person", "department", "month"],
                condition=Q(department__isnull=False),
                name="unique_claim_department",
            ),
            models.UniqueConstraint(
                fields=["person", "month"], condition=Q(department__isnull=True), name="unique_claim_club"
            ),
        ]

    def __str__(self) -> str:
        organizer = self.department.name if self.department_id and self.department else "Verein"
        return f"{self.person} – {organizer} – {self.month:%m/%Y}"

    @property
    def is_locking(self) -> bool:
        return self.status in LOCKING_STATUSES


class ClaimLine(models.Model):
    """Schnappschuss eines Einsatzes beim Einreichen; spätere Änderungen an Satz, Termin oder Funktion ändern ihn
    nicht. Die Teilnahme ist geschützt, solange die Abrechnung eingereicht oder freigegeben ist; beim Zurückgeben
    löst ``services.send_back`` den Verweis (Ruling R17). Der Satz lässt sich nach dem Zurückgeben löschen
    (``rates.rate_in_use``, Ruling R14); die Zeile behält ihre Werte bis zum erneuten Einreichen."""

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="lines", verbose_name="Abrechnung")
    participation = models.ForeignKey(
        "events.Participation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="claim_lines",
        verbose_name="Teilnahme",
    )
    rate_ref = models.ForeignKey(
        HourlyRate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="claim_lines",
        verbose_name="Stundensatz",
    )
    starts_at = models.DateTimeField("Beginn")
    ends_at = models.DateTimeField("Ende")
    event_title = models.CharField("Veranstaltung", max_length=200)
    function_name = models.CharField("Funktion", max_length=100)
    minutes = models.PositiveIntegerField("Minuten")
    rate = models.DecimalField("Satz", max_digits=7, decimal_places=2)
    amount = models.DecimalField("Betrag", max_digits=9, decimal_places=2)

    class Meta:
        ordering = ["starts_at", "pk"]
        verbose_name = "Abrechnungszeile"
        verbose_name_plural = "Abrechnungszeilen"

    def __str__(self) -> str:
        return f"{self.event_title} {self.starts_at:%d.%m.%Y} – {self.function_name}"
