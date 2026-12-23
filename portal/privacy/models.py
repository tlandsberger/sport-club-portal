"""Vormerkung zur Löschung (Spec 5.2). Den Wegfall des Grundes für die Speicherung hält ``lifecycle.refresh`` fest."""

from __future__ import annotations

from django.db import models


class DeletionSchedule(models.Model):
    """Die Person hat keinen Grund für die Speicherung mehr und wird am ``due_on`` gelöscht (sofern nichts sperrt)."""

    person = models.OneToOneField(
        "people.Person", on_delete=models.CASCADE, related_name="deletion_schedule", verbose_name="Person"
    )
    unbound_since = models.DateField("Grund für die Speicherung entfallen am")
    due_on = models.DateField("Löschung am")
    notice_sent_at = models.DateTimeField("Nachricht verschickt", null=True, blank=True)
    created_at = models.DateTimeField("Vorgemerkt am", auto_now_add=True)

    class Meta:
        ordering = ["due_on", "pk"]
        verbose_name = "Vormerkung zur Löschung"
        verbose_name_plural = "Vormerkungen zur Löschung"

    def __str__(self) -> str:
        return f"{self.person}: Löschung am {self.due_on:%d.%m.%Y}"


class UndatedCarry(models.Model):
    """Letzter Lauf von ``lifecycle.refresh``, an dem ein Grund ohne eigenes Enddatum die Person trug (Rolle inkl.
    Gast, Vertretung einer getragenen Minderjährigen, laufender Zeitplan; Ruling R1'). Fällt der Grund weg, ist das
    der früheste mögliche Tag des Wegfalls."""

    person = models.OneToOneField(
        "people.Person", on_delete=models.CASCADE, related_name="undated_carry", verbose_name="Person"
    )
    last_on = models.DateField("Zuletzt getragen am")

    class Meta:
        verbose_name = "Grund ohne Enddatum"
        verbose_name_plural = "Gründe ohne Enddatum"

    def __str__(self) -> str:
        return f"{self.person}: zuletzt getragen am {self.last_on:%d.%m.%Y}"
