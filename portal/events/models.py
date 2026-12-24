"""Kataloge je Veranstalter (Veranstaltungsarten, Funktionen der Übungsleiter), Veranstaltungen, Zeitpläne und Termine.

Veranstalter ist ``department``; leer steht für den Verein. Eindeutige Namen je Veranstalter prüft ``clean`` (also die
Formulare), weil SQLite ``nulls_distinct`` nicht kennt. Die Kataloge haben keine Startwerte.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from portal.core import ordering
from portal.people.models import FieldType, Gender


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


class TargetMode(models.TextChoices):
    REQUIRED = "required", "Vorgabe"
    RECOMMENDED = "recommended", "Empfehlung"


class Event(models.Model):
    """Veranstaltung eines Veranstalters; die Termine stehen in ``Occurrence``."""

    department = models.ForeignKey(
        "club.Department",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Abteilung",
        help_text="Leer = Verein.",
    )
    event_type = models.ForeignKey(
        EventType, on_delete=models.PROTECT, null=True, blank=True, related_name="events", verbose_name="Art"
    )
    title = models.CharField("Name", max_length=200)
    description = models.TextField("Beschreibung", blank=True)
    location = models.CharField("Ort", max_length=200, blank=True)
    location_url = models.URLField("Link zum Ort", blank=True)
    # Externer Ausrichter; Veranstalter (mit Rechten und Sichtbarkeit) bleibt ``department``.
    host = models.CharField("Ausrichter", max_length=200, blank=True, help_text="Leer, wenn ihr selbst ausrichtet.")
    host_url = models.URLField("Link zur Veranstaltung", blank=True)
    capacity = models.PositiveIntegerField("Höchstzahl", null=True, blank=True, validators=[MinValueValidator(1)])
    trainers_count = models.BooleanField("Übungsleiter zählen zur Höchstzahl", default=False)
    target_mode = models.CharField("Zielgruppen gelten als", max_length=20, choices=TargetMode, default="required")
    guests_welcome = models.BooleanField(
        "Gäste willkommen",
        default=False,
        help_text="Übungsleiter und Leitung können Gäste eintragen, die keine Mitglieder sind.",
    )
    # Schlüssel des öffentlichen Anmeldelinks für Gäste; leer, bis er erzeugt wird.
    guest_token = models.CharField(
        "Schlüssel des Anmeldelinks", max_length=64, blank=True, db_index=True, editable=False
    )
    registration_fields = models.ManyToManyField(
        "people.FieldDefinition",
        blank=True,
        related_name="+",
        verbose_name="Abgefragte Abteilungsfelder",
        help_text="Nur Felder der veranstaltenden Abteilung.",
    )
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["title", "pk"]
        verbose_name = "Veranstaltung"
        verbose_name_plural = "Veranstaltungen"

    def __str__(self) -> str:
        return self.title

    @property
    def is_external(self) -> bool:
        return bool(self.host)

    def clean(self) -> None:
        if self.event_type and self.event_type.department_id != self.department_id:
            raise ValidationError({"event_type": "Diese Art gehört zu einem anderen Veranstalter."})


class Weekday(models.IntegerChoices):
    MONDAY = 0, "Montag"
    TUESDAY = 1, "Dienstag"
    WEDNESDAY = 2, "Mittwoch"
    THURSDAY = 3, "Donnerstag"
    FRIDAY = 4, "Freitag"
    SATURDAY = 5, "Samstag"
    SUNDAY = 6, "Sonntag"


class Repeat(models.TextChoices):
    WEEKS = "weeks", "Alle x Wochen"
    MONTH = "month", "Einmal im Monat"


class WeekOfMonth(models.IntegerChoices):
    FIRST = 1, "1."
    SECOND = 2, "2."
    THIRD = 3, "3."
    FOURTH = 4, "4."
    LAST = -1, "letzter"


# Anmeldefenster höchstens ein Jahr (366 Tage) vor dem Termin; größere Werte sprengen die Datumsrechnung.
MAX_HOURS_BEFORE = 8784


class Closure(models.Model):
    """Benannte Gruppe von Zeiträumen, in denen Termine ausfallen (z. B. „Herbstferien“), je Veranstalter. Welche
    Zeitpläne sie nutzen, steht in ``Schedule.closures``."""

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

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "Ferien-Eintrag"
        verbose_name_plural = "Ferien und Feiertage"

    def __str__(self) -> str:
        return self.name


class ClosurePeriod(models.Model):
    """Zeitraum eines Eintrags, ``first`` bis ``last`` einschließlich. ``uid`` stammt aus dem Kalender-Import."""

    closure = models.ForeignKey(Closure, on_delete=models.CASCADE, related_name="periods", verbose_name="Eintrag")
    name = models.CharField("Bezeichnung", max_length=200)
    first = models.DateField("Von")
    last = models.DateField("Bis")
    uid = models.CharField("Kennung im Kalender", max_length=255, blank=True)

    class Meta:
        ordering = ["first", "last", "pk"]
        verbose_name = "Zeitraum"
        verbose_name_plural = "Zeiträume"

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        if self.first and self.last and self.last < self.first:
            raise ValidationError({"last": "Das Ende liegt vor dem Beginn."})


class Schedule(models.Model):
    """Zeitplan einer Veranstaltung; die Termine daraus erzeugt ``schedules.generate``."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="schedules", verbose_name="Veranstaltung")
    weekday = models.PositiveSmallIntegerField("Wochentag", choices=Weekday)
    repeat = models.CharField("Rhythmus", max_length=10, choices=Repeat, default=Repeat.WEEKS)
    interval = models.PositiveSmallIntegerField("Alle … Wochen", default=1, validators=[MinValueValidator(1)])
    week_of_month = models.SmallIntegerField("Welche Woche im Monat", choices=WeekOfMonth, null=True, blank=True)
    start_time = models.TimeField("Von")
    end_time = models.TimeField("Bis")
    valid_from = models.DateField("Gültig ab")
    valid_until = models.DateField("Gültig bis", null=True, blank=True)
    opens_hours_before = models.PositiveIntegerField(
        "Anmeldung öffnet (Stunden vorher)", null=True, blank=True, validators=[MaxValueValidator(MAX_HOURS_BEFORE)]
    )
    closes_hours_before = models.PositiveIntegerField(
        "Anmeldung schließt (Stunden vorher)", null=True, blank=True, validators=[MaxValueValidator(MAX_HOURS_BEFORE)]
    )
    closures = models.ManyToManyField(Closure, blank=True, related_name="schedules", verbose_name="Fällt aus in")
    generated_until = models.DateField("Termine erzeugt bis", null=True, blank=True, editable=False)

    class Meta:
        ordering = ["weekday", "start_time", "pk"]
        verbose_name = "Zeitplan"
        verbose_name_plural = "Zeitpläne"

    def __str__(self) -> str:
        return f"{self.rhythm}, {self.start_time:%H:%M}–{self.end_time:%H:%M}"

    @property
    def rhythm(self) -> str:
        day = self.get_weekday_display()
        if self.repeat == Repeat.MONTH:
            return f"{self.get_week_of_month_display()} {day} im Monat"
        return f"Jede Woche {day}" if self.interval == 1 else f"Alle {self.interval} Wochen {day}"

    def clean(self) -> None:
        errors = {}
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            errors["end_time"] = "Das Ende muss nach dem Beginn liegen."
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            errors["valid_until"] = "„Gültig bis“ liegt vor „Gültig ab“."
        if self.repeat == Repeat.MONTH and self.week_of_month is None:
            errors["week_of_month"] = "Bitte wähle die Woche im Monat."
        if errors:
            raise ValidationError(errors)


class ScheduleTrainer(models.Model):
    """Fest eingeteilter Übungsleiter eines Zeitplans: Er bekommt die Funktion an neuen Terminen des Zeitplans."""

    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE, related_name="trainers", verbose_name="Zeitplan")
    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="schedule_trainers", verbose_name="Person"
    )
    function = models.ForeignKey(
        EventFunction, on_delete=models.PROTECT, related_name="schedule_trainers", verbose_name="Funktion"
    )

    class Meta:
        ordering = ["function__position", "person__last_name", "person__first_name", "pk"]
        verbose_name = "Fest eingeteilter Übungsleiter"
        verbose_name_plural = "Fest eingeteilte Übungsleiter"
        constraints = [models.UniqueConstraint(fields=["schedule", "person"], name="events_one_schedule_trainer")]

    def __str__(self) -> str:
        return f"{self.person} – {self.function}"


class Occurrence(models.Model):
    """Ein Termin. Leerer ``location`` heißt: Ort der Veranstaltung."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="occurrences", verbose_name="Veranstaltung")
    schedule = models.ForeignKey(
        Schedule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="occurrences",
        verbose_name="Zeitplan",
    )
    # Tag, für den der Zeitplan den Termin erzeugt hat; bleibt beim Verschieben, damit er nicht erneut entsteht.
    scheduled_on = models.DateField("Tag laut Zeitplan", null=True, blank=True, editable=False)
    starts_at = models.DateTimeField("Beginn")
    ends_at = models.DateTimeField("Ende")
    location = models.CharField("Ort", max_length=200, blank=True)
    note = models.TextField("Hinweis", blank=True)
    registration_opens_at = models.DateTimeField("Anmeldung öffnet", null=True, blank=True)
    registration_closes_at = models.DateTimeField("Anmeldung schließt", null=True, blank=True)
    is_modified = models.BooleanField("Abweichend", default=False)
    cancelled_at = models.DateTimeField("Abgesagt am", null=True, blank=True)
    cancel_reason = models.CharField("Grund der Absage", max_length=200, blank=True)
    closure_period = models.ForeignKey(
        ClosurePeriod,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="occurrences",
        verbose_name="Abgesagt wegen",
    )
    closure_exempt = models.BooleanField("Findet trotz Ferien statt", default=False)
    trainer_missing_since = models.DateTimeField("Übungsleiter fehlt seit", null=True, blank=True)
    custom_target_groups = models.BooleanField("Eigene Zielgruppen", default=False)
    trainers_count = models.BooleanField("Übungsleiter zählen zur Höchstzahl", null=True, blank=True)
    created_at = models.DateTimeField("Angelegt", default=timezone.now, editable=False)

    class Meta:
        ordering = ["starts_at", "pk"]
        verbose_name = "Termin"
        verbose_name_plural = "Termine"
        constraints = [models.UniqueConstraint(fields=["schedule", "scheduled_on"], name="events_one_per_day")]
        indexes = [models.Index(fields=["starts_at"])]

    def __str__(self) -> str:
        return f"{self.event} am {timezone.localtime(self.starts_at):%d.%m.%Y %H:%M}"

    @property
    def place(self) -> str:
        return self.location or self.event.location

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None

    @property
    def has_started(self) -> bool:
        return self.starts_at <= timezone.now()

    def clean(self) -> None:
        errors = {}
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors["ends_at"] = "Das Ende muss nach dem Beginn liegen."
        opens, closes = self.registration_opens_at, self.registration_closes_at
        if opens and closes and closes <= opens:
            errors["registration_closes_at"] = "Die Anmeldung muss nach dem Öffnen schließen."
        if errors:
            raise ValidationError(errors)


# Zielgruppen


class Criteria(models.Model):
    """Kriterien einer Zielgruppe; alle optional, innerhalb einer Zielgruppe gelten sie zusammen (UND).

    ``field_criteria`` hält die Kriterien für Abteilungsfelder je ``FieldDefinition``-ID (als Text):
    ``{"min": n|null, "max": n|null}`` für Zahl, ``{"options": [Auswahlwert-ID, …]}`` für Auswahl und
    Mehrfachauswahl, ``{"value": true|false}`` für Ja/Nein. ``departments`` gilt nur bei Vereinsveranstaltungen.
    """

    min_age = models.PositiveSmallIntegerField("Alter von", null=True, blank=True, help_text="Nach Jahrgang.")
    max_age = models.PositiveSmallIntegerField("Alter bis", null=True, blank=True, help_text="Nach Jahrgang.")
    genders = models.JSONField("Geschlecht", default=list, blank=True)
    departments = models.ManyToManyField("club.Department", blank=True, related_name="+", verbose_name="Abteilungen")
    field_criteria = models.JSONField("Abteilungsfelder", default=dict, blank=True)

    class Meta:
        abstract = True

    def clean(self) -> None:
        if self.min_age is not None and self.max_age is not None and self.max_age < self.min_age:
            raise ValidationError({"max_age": "„Alter bis“ liegt unter „Alter von“."})
        if not isinstance(self.genders, list) or not set(self.genders) <= set(Gender.values):
            raise ValidationError({"genders": "Ungültige Auswahl."})
        if not isinstance(self.field_criteria, dict):
            raise ValidationError({"field_criteria": "Ungültige Kriterien."})


class TargetGroup(Criteria):
    """Zielgruppe einer Veranstaltung."""

    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="target_groups", verbose_name="Veranstaltung"
    )
    name = models.CharField("Bezeichnung", max_length=100, blank=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Zielgruppe"
        verbose_name_plural = "Zielgruppen"

    def __str__(self) -> str:
        return self.name or "Zielgruppe"


class OccurrenceTargetGroup(Criteria):
    """Eigene Zielgruppe eines Termins (Kopie der Zielgruppen der Veranstaltung, angepasst)."""

    occurrence = models.ForeignKey(
        Occurrence, on_delete=models.CASCADE, related_name="target_groups", verbose_name="Termin"
    )
    name = models.CharField("Bezeichnung", max_length=100, blank=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Zielgruppe des Termins"
        verbose_name_plural = "Zielgruppen der Termine"

    def __str__(self) -> str:
        return self.name or "Zielgruppe"


class TargetGroupTemplate(Criteria):
    """Vorlage für Zielgruppen je Veranstalter; „Aus Vorlage übernehmen“ kopiert die Kriterien."""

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
    description = models.TextField("Beschreibung", blank=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "Zielgruppen-Vorlage"
        verbose_name_plural = "Zielgruppen-Vorlagen"

    def __str__(self) -> str:
        return self.name


class EventFavorite(models.Model):
    """Favorit einer Person: Termine der Veranstaltung erscheinen unter „Meine Termine“ (keine Vereinsdaten, ohne
    Protokoll)."""

    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="event_favorites", verbose_name="Person"
    )
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="favorites", verbose_name="Veranstaltung")
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Favorit"
        verbose_name_plural = "Favoriten"
        constraints = [models.UniqueConstraint(fields=["person", "event"], name="events_one_favorite")]

    def __str__(self) -> str:
        return f"{self.person} – {self.event}"


# Anhänge (Spec 6.12)


def attachment_path(instance: Any, filename: str) -> str:
    """Zufälliger Name je Veranstaltung; vom hochgeladenen Namen bleibt nur die Endung des bereinigten Namens."""
    return f"anhaenge/{instance.event_id}/{secrets.token_hex(16)}{Path(instance.filename).suffix.lower()}"


class EventAttachment(models.Model):
    """Datei an einer Veranstaltung. Ausgeliefert wird nur über Views mit Rechteprüfung; Prüfung und Pflege in
    ``attachments``. ``filename`` ist der bereinigte Name für Anzeige und Download, nie der Speichername."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="attachments", verbose_name="Veranstaltung")
    title = models.CharField("Bezeichnung", max_length=200)
    file = models.FileField("Datei", upload_to=attachment_path, max_length=200)
    filename = models.CharField("Dateiname", max_length=150)
    size = models.PositiveIntegerField("Größe in Byte")
    public = models.BooleanField("Für Gäste sichtbar", default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Hochgeladen von",
    )
    uploaded_at = models.DateTimeField("Hochgeladen am", auto_now_add=True)

    class Meta:
        ordering = ["title", "pk"]
        verbose_name = "Anhang"
        verbose_name_plural = "Anhänge"

    def __str__(self) -> str:
        return self.title


# Teilnahme und Angaben bei der Anmeldung

# Arten eigener Fragen (wie bei Abteilungsfeldern, ohne Datum).
QUESTION_TYPES = (FieldType.TEXT, FieldType.NUMBER, FieldType.CHOICE, FieldType.MULTI_CHOICE, FieldType.BOOLEAN)


class EventQuestion(models.Model):
    """Eigene Frage einer Veranstaltung bei der Anmeldung; die Antwort steht nur an der Teilnahme. ``options`` hält
    die Auswahlwerte als Texte (Auswahl und Mehrfachauswahl)."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="questions", verbose_name="Veranstaltung")
    label = models.CharField("Frage", max_length=200)
    type = models.CharField(
        "Art", max_length=20, choices=[(kind.value, kind.label) for kind in QUESTION_TYPES], default=FieldType.TEXT
    )
    options = models.JSONField("Auswahlwerte", default=list, blank=True)
    required = models.BooleanField("Pflichtangabe", default=False)
    position = models.PositiveIntegerField("Reihenfolge", default=0, blank=True)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "Frage bei der Anmeldung"
        verbose_name_plural = "Fragen bei der Anmeldung"

    def __str__(self) -> str:
        return self.label

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self._state.adding and not self.position:
            top = EventQuestion.objects.filter(event_id=self.event_id).aggregate(top=models.Max("position"))["top"]
            self.position = (top or 0) + 1
        super().save(*args, **kwargs)

    def clean(self) -> None:
        choice = self.type in (FieldType.CHOICE, FieldType.MULTI_CHOICE)
        if not isinstance(self.options, list) or not all(isinstance(item, str) for item in self.options):
            raise ValidationError({"options": "Ungültige Auswahlwerte."})
        if choice and not self.options:
            raise ValidationError({"options": "Bitte gib mindestens einen Auswahlwert an."})
        if not choice:
            self.options = []


def new_guest_token() -> str:
    return secrets.token_urlsafe(24)


class GuestProfile(models.Model):
    """Gastdaten einer Person mit der Rolle Gast (Spec 6.11). Rumpf- und Kontaktdaten stehen an der Person,
    abgefragte Abteilungsfelder im Abteilungsprofil des Veranstalters. ``token`` öffnet die persönliche Gast-Seite."""

    person = models.OneToOneField(
        "people.Person", on_delete=models.CASCADE, related_name="guest_profile", verbose_name="Person"
    )
    home_club = models.CharField("Heimatverein", max_length=200, blank=True)
    emergency_contact = models.CharField("Notfallkontakt", max_length=200, blank=True)
    guardians = models.TextField(
        "Erziehungsberechtigte", blank=True, help_text="Bei Minderjährigen: Name und Erreichbarkeit."
    )
    consent_at = models.DateTimeField("Datenschutzhinweis zugestimmt am", null=True, blank=True)
    token = models.CharField("Schlüssel der Gast-Seite", max_length=64, unique=True, default=new_guest_token)
    confirmed_at = models.DateTimeField("Bestätigt am", null=True, blank=True)
    # Über den öffentlichen Anmeldelink entstanden (Double-Opt-in); ohne Bestätigung nach 24 Stunden gelöscht.
    via_link = models.BooleanField("Über den Anmeldelink", default=False, editable=False)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Gastdaten"
        verbose_name_plural = "Gastdaten"

    def __str__(self) -> str:
        return str(self.person)


class GuestSignupLog(models.Model):
    """Anmeldung über den öffentlichen Anmeldelink, für die Begrenzung je IP-Adresse. ``ip_hash`` ist ein SHA-256 der
    Adresse mit dem geheimen Schlüssel des Portals; die Adresse selbst wird nicht gespeichert. Nach einem Tag
    gelöscht."""

    ip_hash = models.CharField("IP-Adresse (Hash)", max_length=64, db_index=True)
    created_at = models.DateTimeField("Angelegt", default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Anmeldung über den Anmeldelink"
        verbose_name_plural = "Anmeldungen über den Anmeldelink"

    def __str__(self) -> str:
        return f"{timezone.localtime(self.created_at):%d.%m.%Y %H:%M}"


# Schnellzugang (Spec 6.12): Alphabet ohne verwechselbare Zeichen (0/O, 1/I/L).
QUICK_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
QUICK_CODE_LENGTH = 6


class QuickLink(models.Model):
    """Kurzer Code für genau eine Veranstaltung oder einen Termin. Er öffnet nichts: ``quicklinks.resolve`` führt nur
    weiter, wenn der Benutzer das Ziel sieht."""

    code = models.CharField(
        "Code",
        max_length=QUICK_CODE_LENGTH,
        unique=True,
        validators=[RegexValidator(rf"^[{QUICK_CODE_ALPHABET}]{{{QUICK_CODE_LENGTH}}}$", "Ungültiger Code.")],
    )
    event = models.OneToOneField(
        Event, on_delete=models.CASCADE, null=True, blank=True, related_name="quick_link", verbose_name="Veranstaltung"
    )
    occurrence = models.OneToOneField(
        Occurrence, on_delete=models.CASCADE, null=True, blank=True, related_name="quick_link", verbose_name="Termin"
    )
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Schnellzugang"
        verbose_name_plural = "Schnellzugänge"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(event__isnull=False, occurrence__isnull=True)
                | models.Q(event__isnull=True, occurrence__isnull=False),
                name="events_quicklink_one_target",
                violation_error_message="Wähle entweder eine Veranstaltung oder einen Termin.",
            )
        ]

    def __str__(self) -> str:
        return self.code


def new_feed_token() -> str:
    return secrets.token_urlsafe(32)


class CalendarFeed(models.Model):
    """Kalender-Abo eines Benutzers für eine eigene oder vertretene Person. Der Schlüssel öffnet den Feed ohne
    Anmeldung; ob der Benutzer die Person noch vertritt, prüft ``calendar`` bei jedem Abruf."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="calendar_feeds", verbose_name="Benutzer"
    )
    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="calendar_feeds", verbose_name="Person"
    )
    token = models.CharField("Schlüssel", max_length=64, unique=True, default=new_feed_token, editable=False)
    created_at = models.DateTimeField("Erzeugt am", default=timezone.now, editable=False)
    last_fetched_at = models.DateTimeField("Zuletzt abgerufen", null=True, blank=True, editable=False)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Kalender-Abo"
        verbose_name_plural = "Kalender-Abos"
        constraints = [models.UniqueConstraint(fields=["user", "person"], name="events_one_calendar_feed")]

    def __str__(self) -> str:
        return f"{self.person} für {self.user}"


class CalendarHint(models.Model):
    """Der Hinweis aufs Kalender-Abo unter „Termine“ ist erledigt: ausgeblendet oder ein Abo wurde abgerufen."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="calendar_hint", verbose_name="Benutzer"
    )
    dismissed_at = models.DateTimeField("Erledigt am", default=timezone.now)

    class Meta:
        ordering = ["pk"]
        verbose_name = "Kalender-Hinweis"
        verbose_name_plural = "Kalender-Hinweise"

    def __str__(self) -> str:
        return str(self.user)


class ParticipationStatus(models.TextChoices):
    REGISTERED = "registered", "angemeldet"
    WAITLIST = "waitlist", "Warteliste"
    CANCELLED = "cancelled", "abgemeldet"
    # Gast über den Anmeldelink, noch nicht bestätigt: zählt nirgends mit, nur die Gast-Seite zeigt sie (Ruling R1).
    PENDING = "pending", "unbestätigt"


# Status, die wie „abgemeldet“ nirgends mitzählen (Plätze, Warteliste, Sichtbarkeit, Listen, Benachrichtigungen).
INACTIVE_STATUSES = (ParticipationStatus.CANCELLED, ParticipationStatus.PENDING)


class Participation(models.Model):
    """Teilnahme einer Person an einem Termin; mit ``function`` als Übungsleiter, sonst als Teilnehmer.

    ``answers`` hält die Angaben bei der Anmeldung: ``{"f<FieldDefinition-ID>": Wert, "q<EventQuestion-ID>": Wert}``,
    Abteilungsfelder in der gespeicherten Form der Felder, eigene Fragen mit den Texten der Auswahlwerte.
    ``registered_at`` ist der Zeitpunkt der letzten Anmeldung (Reihenfolge der Warteliste).
    """

    occurrence = models.ForeignKey(
        Occurrence, on_delete=models.CASCADE, related_name="participations", verbose_name="Termin"
    )
    person = models.ForeignKey(
        "people.Person", on_delete=models.CASCADE, related_name="event_participations", verbose_name="Person"
    )
    function = models.ForeignKey(
        EventFunction,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="participations",
        verbose_name="Funktion",
    )
    status = models.CharField(
        "Status", max_length=20, choices=ParticipationStatus, default=ParticipationStatus.REGISTERED
    )
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Angemeldet von",
    )
    exception_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Als Ausnahme eingetragen von",
    )
    off_target = models.BooleanField("Außerhalb der Zielgruppe", default=False)
    answers = models.JSONField("Angaben", default=dict, blank=True)
    note = models.TextField("Hinweis", blank=True)
    confirmed_at = models.DateTimeField("Stunden bestätigt am", null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Stunden bestätigt von",
    )
    minutes = models.PositiveIntegerField("Bestätigte Minuten", null=True, blank=True)
    registered_at = models.DateTimeField("Angemeldet am", default=timezone.now)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)
    updated_at = models.DateTimeField("Geändert", auto_now=True)

    class Meta:
        ordering = ["registered_at", "pk"]
        verbose_name = "Teilnahme"
        verbose_name_plural = "Teilnahmen"
        constraints = [models.UniqueConstraint(fields=["occurrence", "person"], name="events_one_participation")]

    def __str__(self) -> str:
        return f"{self.person} – {self.occurrence}"

    @property
    def is_active(self) -> bool:
        return self.status not in INACTIVE_STATUSES
