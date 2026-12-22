"""Personen, Vereins- und Abteilungsmitgliedschaften, Rollen und Vertreter."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.text import slugify

from portal.club.models import Department


class Gender(models.TextChoices):
    FEMALE = "w", "weiblich"
    MALE = "m", "männlich"
    DIVERSE = "d", "divers"


class Person(models.Model):
    CORE_FIELDS = ("first_name", "last_name", "birth_date", "gender")
    CONTACT_FIELDS = ("street", "postal_code", "city", "country", "email", "phone")

    first_name = models.CharField("Vorname", max_length=100, blank=True)
    last_name = models.CharField("Nachname", max_length=100, blank=True)
    birth_date = models.DateField("Geburtsdatum", null=True, blank=True)
    gender = models.CharField("Geschlecht", max_length=1, choices=Gender.choices, blank=True)
    street = models.CharField("Straße und Hausnummer", max_length=200, blank=True)
    postal_code = models.CharField("Postleitzahl", max_length=10, blank=True)
    city = models.CharField("Ort", max_length=100, blank=True)
    country = models.CharField("Land", max_length=100, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    phone = models.CharField("Telefon", max_length=50, blank=True)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)
    updated_at = models.DateTimeField("Geändert", auto_now=True)

    class Meta:
        ordering = ["last_name", "first_name", "pk"]
        verbose_name = "Person"
        verbose_name_plural = "Personen"

    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


def _active(joined_on: date, left_on: date | None, on: date | None) -> bool:
    day = on or timezone.localdate()
    return joined_on <= day and (left_on is None or day <= left_on)


class ClubMembership(models.Model):
    person = models.OneToOneField(Person, on_delete=models.CASCADE, related_name="club_membership")
    member_number = models.CharField("Mitgliedsnummer", max_length=50, null=True, blank=True, unique=True)
    joined_on = models.DateField("Eintritt")
    left_on = models.DateField("Austritt", null=True, blank=True)

    class Meta:
        verbose_name = "Vereinsmitgliedschaft"
        verbose_name_plural = "Vereinsmitgliedschaften"
        constraints = [
            models.CheckConstraint(
                condition=Q(left_on__isnull=True) | Q(left_on__gte=F("joined_on")), name="club_left_after_joined"
            )
        ]

    def __str__(self) -> str:
        return f"{self.person} (Verein)"

    def is_active(self, on: date | None = None) -> bool:
        return _active(self.joined_on, self.left_on, on)


class DepartmentMembership(models.Model):
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="department_memberships")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="memberships")
    joined_on = models.DateField("Eintritt")
    left_on = models.DateField("Austritt", null=True, blank=True)

    class Meta:
        ordering = ["joined_on", "pk"]
        verbose_name = "Abteilungsmitgliedschaft"
        verbose_name_plural = "Abteilungsmitgliedschaften"
        constraints = [
            models.CheckConstraint(
                condition=Q(left_on__isnull=True) | Q(left_on__gte=F("joined_on")), name="department_left_after_joined"
            )
        ]

    def __str__(self) -> str:
        return f"{self.person} ({self.department})"

    def is_active(self, on: date | None = None) -> bool:
        return _active(self.joined_on, self.left_on, on)


class RoleKind(models.TextChoices):
    TRAINER = "trainer", "Übungsleiter"
    DEPARTMENT_HEAD = "department_head", "Abteilungsleiter"
    DEPARTMENT_ADMIN = "department_admin", "Abteilungsadministrator"
    CLUB_HEAD = "club_head", "Vereinsleiter"
    CLUB_ADMIN = "club_admin", "Vereinsadministrator"
    # Entsteht nur über ``portal.events.guests`` (Abteilung = Veranstalter, leer = Verein), wird nie vergeben.
    GUEST = "guest", "Gast"


DEPARTMENT_KINDS = {RoleKind.DEPARTMENT_HEAD, RoleKind.DEPARTMENT_ADMIN}
CLUB_KINDS = {RoleKind.CLUB_HEAD, RoleKind.CLUB_ADMIN}


class RoleAssignment(models.Model):
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="role_assignments")
    kind = models.CharField("Rolle", max_length=20, choices=RoleKind.choices)
    department = models.ForeignKey(
        Department, verbose_name="Abteilung", null=True, blank=True, on_delete=models.CASCADE, related_name="roles"
    )
    allows_self_approval = models.BooleanField("Darf eigene Abrechnungen freigeben", default=False)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Rolle"
        verbose_name_plural = "Rollen"
        constraints = [
            models.CheckConstraint(
                condition=~Q(kind__in=sorted(k.value for k in CLUB_KINDS)) | Q(department__isnull=True),
                name="club_roles_without_department",
            ),
            models.CheckConstraint(
                condition=~Q(kind__in=sorted(k.value for k in DEPARTMENT_KINDS)) | Q(department__isnull=False),
                name="department_roles_with_department",
            ),
            models.CheckConstraint(
                condition=Q(allows_self_approval=False) | Q(kind=RoleKind.DEPARTMENT_HEAD.value),
                name="self_approval_only_department_head",
            ),
            models.UniqueConstraint(
                fields=["person", "kind", "department"],
                condition=Q(department__isnull=False),
                name="unique_role_with_department",
            ),
            models.UniqueConstraint(
                fields=["person", "kind"], condition=Q(department__isnull=True), name="unique_role_without_department"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.person}: {self.get_kind_display()}"


class Representation(models.Model):
    representative = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="representations")
    represented = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="representatives")
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Vertretung"
        verbose_name_plural = "Vertretungen"
        constraints = [
            models.UniqueConstraint(fields=["representative", "represented"], name="unique_representation"),
            models.CheckConstraint(condition=~Q(representative=F("represented")), name="representation_not_self"),
        ]

    def __str__(self) -> str:
        return f"{self.representative} vertritt {self.represented}"


# Eigene Felder je Abteilung


class FieldType(models.TextChoices):
    TEXT = "text", "Text"
    NUMBER = "number", "Zahl"
    DATE = "date", "Datum"
    BOOLEAN = "boolean", "Ja/Nein"
    CHOICE = "choice", "Auswahl"
    MULTI_CHOICE = "multi_choice", "Mehrfachauswahl"


_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "ae", "Ö": "oe", "Ü": "ue", "ß": "ss"})


class FieldDefinition(models.Model):
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name="fields")
    key = models.SlugField("Schlüssel", max_length=60, editable=False)
    label = models.CharField("Bezeichnung", max_length=100)
    type = models.CharField("Art", max_length=20, choices=FieldType.choices, default=FieldType.TEXT)
    unit = models.CharField("Einheit", max_length=20, blank=True)
    required = models.BooleanField("Pflichtfeld", default=False)
    self_editable = models.BooleanField("Selbst änderbar", default=True)
    position = models.PositiveIntegerField("Reihenfolge", default=0)
    is_active = models.BooleanField("Aktiv", default=True)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Eigenes Feld"
        verbose_name_plural = "Eigene Felder"
        constraints = [models.UniqueConstraint(fields=["department", "key"], name="field_key_unique_per_department")]

    def __str__(self) -> str:
        return f"{self.label} ({self.department})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self.key:
            self.key = self._make_key()
        if self.type != FieldType.NUMBER:
            self.unit = ""
        super().save(*args, **kwargs)

    def _make_key(self) -> str:
        """Schlüssel aus der Bezeichnung, höchstens 60 Zeichen; bei Gleichheit mit Zusatz ``_2``, ``_3`` …"""
        limit = FieldDefinition._meta.get_field("key").max_length or 60
        base = slugify(self.label.translate(_UMLAUTS)).replace("-", "_")[:limit].strip("_") or "feld"
        key, number = base, 2
        others = FieldDefinition.objects.filter(department_id=self.department_id).exclude(pk=self.pk)
        while others.filter(key=key).exists():
            suffix = f"_{number}"
            key, number = f"{base[: limit - len(suffix)].rstrip('_')}{suffix}", number + 1
        return key


class FieldOption(models.Model):
    field = models.ForeignKey(FieldDefinition, on_delete=models.CASCADE, related_name="options")
    label = models.CharField("Bezeichnung", max_length=100)
    position = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Auswahlwert"
        verbose_name_plural = "Auswahlwerte"

    def __str__(self) -> str:
        return self.label


class DepartmentProfile(models.Model):
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="department_profiles")
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name="profiles")
    values = models.JSONField("Werte", default=dict, blank=True)

    class Meta:
        verbose_name = "Abteilungsprofil"
        verbose_name_plural = "Abteilungsprofile"
        constraints = [models.UniqueConstraint(fields=["person", "department"], name="profile_unique_per_pair")]

    def __str__(self) -> str:
        return f"{self.person} ({self.department})"
