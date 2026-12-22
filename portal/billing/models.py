"""Abrechnung der Übungsleiter (Etappe 3). Sätze und Abrechnungen bleiben dauerhaft: Fremdschlüssel auf die Person
sind ``PROTECT``."""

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
        "people.Person", on_delete=models.PROTECT, related_name="hourly_rates", verbose_name="Person"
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
