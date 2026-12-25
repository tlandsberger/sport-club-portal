"""Mitgliedschaft: Einstellungen (Gläubiger-ID, Mandatstext, Antragsformular, Alter für Tarife), Kündigungsregeln
und Tarife, erklärte Austritte, Mitgliedsanträge, Tarifzuordnungen und SEPA-Mandate."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from portal.club.models import Department
from portal.core import crypto
from portal.people.models import DepartmentMembership, Person

DEFAULT_MANDATE_TEXT = (
    "Ich ermächtige {Verein}, Zahlungen von meinem Konto mittels Lastschrift einzuziehen. Zugleich weise ich mein "
    "Kreditinstitut an, die von {Verein} auf mein Konto gezogenen Lastschriften einzulösen.\n\n"
    "Hinweis: Ich kann innerhalb von acht Wochen, beginnend mit dem Belastungsdatum, die Erstattung des belasteten "
    "Betrages verlangen. Es gelten dabei die mit meinem Kreditinstitut vereinbarten Bedingungen.\n\n"
    "Gläubiger-ID: {Gläubiger-ID}\nMandatsreferenz: {Mandatsreferenz}"
)


class AgeMode(models.TextChoices):
    YEAR = "year", "Jahrgang"
    BIRTHDATE = "birthdate", "Geburtsdatum"


class MembershipSettings(models.Model):
    """Einstellungen der Mitgliedschaft (Singleton, ``pk=1``)."""

    accepting = models.BooleanField("Mitgliedsanträge annehmen", default=False)
    creditor_id = models.CharField("Gläubiger-ID", max_length=35, blank=True)
    mandate_text = models.TextField("Mandatstext", default=DEFAULT_MANDATE_TEXT)
    age_mode = models.CharField("Alter für Tarife", max_length=10, choices=AgeMode, default=AgeMode.YEAR)
    updated_at = models.DateTimeField("Geändert", auto_now=True)

    class Meta:
        verbose_name = "Einstellungen der Mitgliedschaft"
        verbose_name_plural = "Einstellungen der Mitgliedschaft"

    def __str__(self) -> str:
        return "Einstellungen der Mitgliedschaft"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> MembershipSettings:
        return cls.objects.get_or_create(pk=1)[0]


class NoticePeriod(models.TextChoices):
    MONTH = "month", "Monatsende"
    QUARTER = "quarter", "Quartalsende"
    HALF_YEAR = "half_year", "Halbjahresende"
    YEAR = "year", "Jahresende"


class NoticeRule(models.Model):
    """Kündigungsregeln des Vereins (``department`` leer) bzw. abweichend für eine Abteilung."""

    department = models.OneToOneField(
        Department,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notice_rule",
        verbose_name="Abteilung",
    )
    months = models.PositiveSmallIntegerField(
        "Frist in Monaten", default=3, validators=[MinValueValidator(0), MaxValueValidator(24)]
    )
    period = models.CharField("Termin", max_length=10, choices=NoticePeriod, default=NoticePeriod.QUARTER)
    text = models.TextField("Hinweistext", blank=True)

    class Meta:
        verbose_name = "Kündigungsregeln"
        verbose_name_plural = "Kündigungsregeln"
        constraints = [
            # Höchstens eine Regel des Vereins (``department`` leer); die Abteilungen sind über ``OneToOneField``
            # eindeutig.
            models.UniqueConstraint(
                Coalesce("department", Value(0)),
                name="membership_one_club_notice_rule",
                violation_error_message="Für den Verein gibt es schon Kündigungsregeln.",
            ),
        ]

    def __str__(self) -> str:
        owner = "Verein" if self.department is None else str(self.department)
        return f"Kündigungsregeln {owner}"


class Interval(models.TextChoices):
    YEARLY = "yearly", "jährlich"
    HALF_YEARLY = "half_yearly", "halbjährlich"
    QUARTERLY = "quarterly", "vierteljährlich"
    MONTHLY = "monthly", "monatlich"


class Tariff(models.Model):
    """Vereinstarif (``department`` leer) oder Abteilungstarif. Altersgrenzen einschließlich: „ab ``min_age``“,
    „bis einschließlich ``max_age``“ (Alter nach der Einstellung „Alter für Tarife“)."""

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tariffs",
        verbose_name="Abteilung",
    )
    name = models.CharField("Name", max_length=100)
    amount = models.DecimalField("Betrag", max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    interval = models.CharField("Zahlungsrhythmus", max_length=12, choices=Interval, default=Interval.YEARLY)
    min_age = models.PositiveSmallIntegerField(
        "Ab Alter", null=True, blank=True, validators=[MaxValueValidator(120)], help_text="Leer: ohne Untergrenze."
    )
    max_age = models.PositiveSmallIntegerField(
        "Bis einschließlich Alter",
        null=True,
        blank=True,
        validators=[MaxValueValidator(120)],
        help_text="Leer: ohne Obergrenze.",
    )
    is_active = models.BooleanField("Aktiv", default=True)
    position = models.PositiveIntegerField("Reihenfolge", default=0)

    class Meta:
        ordering = ["position", "name", "pk"]
        verbose_name = "Tarif"
        verbose_name_plural = "Tarife"

    def __str__(self) -> str:
        return self.name

    @property
    def age_label(self) -> str:
        if self.min_age is not None and self.max_age is not None:
            return f"{self.min_age} bis {self.max_age} Jahre"
        if self.min_age is not None:
            return f"ab {self.min_age} Jahre"
        if self.max_age is not None:
            return f"bis einschließlich {self.max_age} Jahre"
        return ""

    def fits_age(self, age: int | None) -> bool:
        if self.min_age is None and self.max_age is None:
            return True
        if age is None:
            return False
        return (self.min_age is None or age >= self.min_age) and (self.max_age is None or age <= self.max_age)


class Resignation(models.Model):
    """Erklärter Austritt aus dem Verein (``department`` leer) oder einer Abteilung. ``left_on`` ist das wirksame
    Datum (wie an der Mitgliedschaft). ``ended_departments`` (nur Verein): die Abteilungszeiten, die dieser Austritt
    beendet bzw. vorgezogen hat, je ``{"id": <DepartmentMembership>, "left_on": <Datum ohne diesen Austritt oder
    None>}`` – das Zurücknehmen stellt genau diese wieder her."""

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="resignations", verbose_name="Person")
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="resignations",
        verbose_name="Abteilung",
    )
    department_membership = models.ForeignKey(
        DepartmentMembership,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resignations",
        verbose_name="Abteilungsmitgliedschaft",
    )
    received_on = models.DateField("Eingang")
    left_on = models.DateField("Austritt zum")
    # Eintritt zur Zeit der Erklärung (ein Wiedereintritt überschreibt ihn an der Mitgliedschaft); leer: unbekannt.
    joined_on = models.DateField("Mitglied seit", null=True, blank=True)
    declared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Erklärt von",
    )
    by_head = models.BooleanField("Von der Vereinsleitung eingetragen", default=False)
    ended_departments = models.JSONField("Beendete Abteilungen", default=list, blank=True)
    withdrawn_at = models.DateTimeField("Zurückgenommen", null=True, blank=True)
    acknowledged_at = models.DateTimeField("Zur Kenntnis genommen", null=True, blank=True)
    created_at = models.DateTimeField("Erklärt", auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Austritt"
        verbose_name_plural = "Austritte"

    def __str__(self) -> str:
        where = "Verein" if self.department is None else str(self.department)
        return f"Austritt {self.person} ({where})"

    @property
    def is_withdrawn(self) -> bool:
        return self.withdrawn_at is not None


class RequestStatus(models.TextChoices):
    DRAFT = "draft", "unbestätigt"
    SUBMITTED = "submitted", "eingegangen"
    ACCEPTED = "accepted", "angenommen"
    REJECTED = "rejected", "abgelehnt"
    PARTLY = "partly", "teilweise angenommen"


class MembershipRequest(models.Model):
    """Mitgliedsantrag für eine Person. ``person``: die vorhandene Person (Antrag unter „Ich“), sonst leer (neue
    Person, Daten in ``applicant``). ``guardian``: erziehungsberechtigte Person bei Minderjährigen (Name, E-Mail,
    Telefon). ``email`` ist die Kontaktadresse (bei Minderjährigen die der erziehungsberechtigten Person). Über das
    öffentliche Formular gilt der Antrag erst mit ``confirmed_at`` als gestellt (``status`` „eingegangen“).
    ``consents``: je Einwilligungs-Vorlage ``{"template": ID, "version": ID, "number": Nummer, "granted": bool}``.
    Kontoinhaber und IBAN verschlüsselt (``portal.core.crypto``); ``mandate_text`` ist der angezeigte Text mit
    eingesetztem Verein und Gläubiger-ID, die Mandatsreferenz vergibt erst das Annehmen."""

    status = models.CharField("Stand", max_length=10, choices=RequestStatus, default=RequestStatus.DRAFT)
    person = models.ForeignKey(
        Person,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="membership_requests",
        verbose_name="Person",
    )
    applicant = models.JSONField("Angaben zur Person", default=dict, blank=True)
    guardian = models.JSONField("Erziehungsberechtigte Person", null=True, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    confirm_token = models.CharField("Bestätigungscode", max_length=64, blank=True, db_index=True)
    confirmed_at = models.DateTimeField("Bestätigt", null=True, blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Gestellt von",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Entschieden von",
    )
    decided_at = models.DateTimeField("Entschieden", null=True, blank=True)
    reject_reason = models.TextField("Begründung der Ablehnung", blank=True)
    consents = models.JSONField("Einwilligungen", default=list, blank=True)
    account_holder_encrypted = models.TextField("Kontoinhaber (verschlüsselt)", blank=True)
    iban_encrypted = models.TextField("IBAN (verschlüsselt)", blank=True)
    bic = models.CharField("BIC", max_length=11, blank=True)
    mandate_text = models.TextField("Mandatstext", blank=True)
    mandate_agreed_at = models.DateTimeField("SEPA-Mandat erteilt", null=True, blank=True)
    ip_hash = models.CharField("IP-Adresse (Hash)", max_length=64, blank=True, db_index=True)
    # Kennung des Zwischenstands im Formular: Ein Zwischenstand ergibt höchstens einen Antrag (Doppelklick).
    form_key = models.CharField("Kennung des Formulars", max_length=64, blank=True)
    # Angenommene Anträge werden nach der Entscheidung auf sie reduziert (``retention``): Antrags- und Bankdaten leer.
    reduced_at = models.DateTimeField("Auf die Entscheidung reduziert", null=True, blank=True)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Mitgliedsantrag"
        verbose_name_plural = "Mitgliedsanträge"
        constraints = [
            models.UniqueConstraint(fields=["form_key"], condition=~Q(form_key=""), name="membership_request_form_key")
        ]

    # Nicht gespeichert: Hinweise aus dem Entscheiden, z. B. warum keine Einladung verschickt wurde (``decide``).
    notes: tuple[str, ...] = ()

    def __str__(self) -> str:
        return f"Mitgliedsantrag {self.display_name}"

    @property
    def display_name(self) -> str:
        if self.person is not None:
            return self.person.display_name
        return f"{self.applicant.get('first_name', '')} {self.applicant.get('last_name', '')}".strip()

    def set_bank(self, holder: str, iban: str) -> None:
        self.account_holder_encrypted = crypto.encrypt(holder)
        self.iban_encrypted = crypto.encrypt(iban)

    def bank(self) -> tuple[str, str]:
        """Kontoinhaber und IBAN im Klartext; ``crypto.DecryptError``, wenn der Geheimschlüssel gewechselt hat."""
        return crypto.decrypt(self.account_holder_encrypted), crypto.decrypt(self.iban_encrypted)


class Decision(models.TextChoices):
    PENDING = "pending", "offen"
    ACCEPTED = "accepted", "angenommen"
    REJECTED = "rejected", "abgelehnt"


class RequestItem(models.Model):
    """Eine beantragte Mitgliedschaft: im Verein (``department`` leer) oder in einer Abteilung, mit Tarif."""

    request = models.ForeignKey(
        MembershipRequest, on_delete=models.CASCADE, related_name="items", verbose_name="Mitgliedsantrag"
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="membership_request_items",
        verbose_name="Abteilung",
    )
    tariff = models.ForeignKey(Tariff, on_delete=models.PROTECT, related_name="request_items", verbose_name="Tarif")
    decision = models.CharField("Entscheidung", max_length=10, choices=Decision, default=Decision.PENDING)
    joined_on = models.DateField("Eintritt", null=True, blank=True)
    reason = models.TextField("Begründung", blank=True)

    class Meta:
        ordering = ["request", "pk"]
        verbose_name = "Beantragte Mitgliedschaft"
        verbose_name_plural = "Beantragte Mitgliedschaften"

    def __str__(self) -> str:
        return "Verein" if self.department is None else str(self.department)


class TariffAssignment(models.Model):
    """Tarif einer Mitgliedschaft: im Verein (``department`` leer) oder in einer Abteilung; je Person und
    Mitgliedschaft höchstens einer (ändern über ``tariffs.assign``)."""

    person = models.ForeignKey(
        Person, on_delete=models.CASCADE, related_name="tariff_assignments", verbose_name="Person"
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tariff_assignments",
        verbose_name="Abteilung",
    )
    tariff = models.ForeignKey(Tariff, on_delete=models.PROTECT, related_name="assignments", verbose_name="Tarif")
    since = models.DateField("Seit")

    class Meta:
        ordering = ["person", "department", "pk"]
        verbose_name = "Tarifzuordnung"
        verbose_name_plural = "Tarifzuordnungen"
        constraints = [
            # Je Person ein Vereinstarif (``department`` leer) und je Abteilung einer.
            models.UniqueConstraint(
                "person", Coalesce("department", Value(0)), name="membership_one_tariff_per_membership"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.person}: {self.tariff}"


class MandateKind(models.TextChoices):
    REQUEST = "request", "Mitgliedsantrag"
    OWN = "own", "Meine Daten"
    PAPER = "paper", "auf Papier erfasst"


class Mandate(models.Model):
    """SEPA-Mandat einer Person; gilt für alle ihre Mitgliedschaften. Kontoinhaber und IBAN verschlüsselt
    (``portal.core.crypto``). ``reference`` ist die Mandatsreferenz ``M-<JJJJ>-<NNNNN>`` (nie neu vergeben, Zähler
    ``MandateNumber``), ``text`` der erteilte Mandatstext als Schnappschuss. Ein beendetes Mandat hat ``ended_on``."""

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="mandates", verbose_name="Person")
    holder_encrypted = models.TextField("Kontoinhaber (verschlüsselt)")
    iban_encrypted = models.TextField("IBAN (verschlüsselt)")
    bic = models.CharField("BIC", max_length=11, blank=True)
    reference = models.CharField("Mandatsreferenz", max_length=35, unique=True)
    granted_on = models.DateField("Erteilt am")
    kind = models.CharField("Art", max_length=10, choices=MandateKind)
    text = models.TextField("Mandatstext", blank=True)
    ended_on = models.DateField("Beendet am", null=True, blank=True)
    ended_reason = models.CharField("Grund für das Ende", max_length=200, blank=True)
    # Austritt aus dem Verein, mit dem das Mandat endet (lebt beim Zurücknehmen wieder auf, folgt dem Datum)
    ended_resignation = models.ForeignKey(
        Resignation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ended_mandates",
        verbose_name="Endet mit dem Austritt",
    )
    # Vom täglichen Job beendet: läuft wieder, wenn der Vereinsaustritt zurückgenommen oder verlegt wird.
    ended_automatically = models.BooleanField("Automatisch beendet", default=False)
    # Neue Bankverbindung unter „Meine Daten“: von der Vereinsleitung zur Kenntnis genommen
    acknowledged_at = models.DateTimeField("Zur Kenntnis genommen", null=True, blank=True)
    created_at = models.DateTimeField("Angelegt", auto_now_add=True)

    class Meta:
        ordering = ["person", "-granted_on", "-pk"]
        verbose_name = "SEPA-Mandat"
        verbose_name_plural = "SEPA-Mandate"

    def __str__(self) -> str:
        return f"SEPA-Mandat {self.reference}"

    @property
    def is_active(self) -> bool:
        """Läuft heute noch (ein Ende mit dem Austritt kann in der Zukunft liegen)."""
        return self.ended_on is None or self.ended_on >= timezone.localdate()

    def set_bank(self, holder: str, iban: str) -> None:
        self.holder_encrypted = crypto.encrypt(holder)
        self.iban_encrypted = crypto.encrypt(iban)

    def bank(self) -> tuple[str, str]:
        """Kontoinhaber und IBAN im Klartext; ``crypto.DecryptError``, wenn der Geheimschlüssel gewechselt hat."""
        return crypto.decrypt(self.holder_encrypted), crypto.decrypt(self.iban_encrypted)


class MandateNumber(models.Model):
    """Zuletzt vergebene Mandatsreferenz je Jahr, damit Referenzen auch nach dem Löschen nie neu vergeben werden."""

    year = models.PositiveIntegerField("Jahr", unique=True)
    last = models.PositiveIntegerField("Zuletzt vergeben", default=0)

    class Meta:
        ordering = ["year"]
        verbose_name = "Zähler der Mandatsreferenzen"
        verbose_name_plural = "Zähler der Mandatsreferenzen"

    def __str__(self) -> str:
        return f"{self.year}: {self.last}"
