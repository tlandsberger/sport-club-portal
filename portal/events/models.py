"""Kataloge je Veranstalter: Veranstaltungsarten und Funktionen der Übungsleiter.

Veranstalter ist ``department``; leer steht für den Verein. Eindeutige Namen je Veranstalter prüft ``clean`` (also die
Formulare), weil SQLite ``nulls_distinct`` nicht kennt. Die Kataloge haben keine Startwerte.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models

from portal.core import ordering


class CatalogEntry(models.Model):
    """Gemeinsames von Art und Funktion."""

    department = models.ForeignKey(
        "club.Department",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Abteilung",
        help_text="Leer = Verein.",
    )
    name = models.CharField("Name", max_length=100)
    position = models.PositiveIntegerField("Reihenfolge", default=0, blank=True)
    is_active = models.BooleanField("Aktiv", default=True)

    class Meta:
        abstract = True
        ordering = ["position", "name"]

    def __str__(self) -> str:
        return self.name

    def save(self, *args: Any, **kwargs: Any) -> None:
        ordering.append(self, "position")
        super().save(*args, **kwargs)

    def clean(self) -> None:
        same = type(self)._default_manager.filter(department=self.department_id, name__iexact=self.name)
        if self.name and same.exclude(pk=self.pk).exists():
            raise ValidationError({"name": f"„{self.name}“ gibt es bereits."})


class EventType(CatalogEntry):
    class Meta(CatalogEntry.Meta):
        verbose_name = "Veranstaltungsart"
        verbose_name_plural = "Veranstaltungsarten"


class EventFunction(CatalogEntry):
    """Funktion eines Übungsleiters an einem Termin."""

    event_types = models.ManyToManyField(
        EventType, blank=True, related_name="functions", verbose_name="Veranstaltungsarten"
    )
    is_billable = models.BooleanField("Abrechnungsrelevant", default=False)

    class Meta(CatalogEntry.Meta):
        verbose_name = "Funktion"
        verbose_name_plural = "Funktionen"
