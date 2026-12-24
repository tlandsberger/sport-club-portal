"""Formulare der Schritte des Mitgliedsantrags (öffentlich und unter „Ich“). Die Schritte prüfen, was sie sehen;
das Ganze prüft ``services.prepare`` beim Absenden noch einmal."""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils import formats, timezone

from portal.club.models import Department
from portal.compliance.models import Template, TemplateVersion
from portal.people.models import Gender, Person

from . import services
from .mandates_validation import normalize_bic, normalize_iban
from .models import Tariff

YES, NO = "yes", "no"
NOT_CHOSEN = "Nicht beantragen"


def tariff_label(tariff: Tariff) -> str:
    amount = formats.number_format(tariff.amount, 2, use_l10n=True, force_grouping=True)
    label = f"{tariff.name} – {amount} € {tariff.get_interval_display()}"
    return f"{label} ({tariff.age_label})" if tariff.age_label else label


class PersonForm(forms.Form):
    """Angaben zur Person; bei Minderjährigen die erziehungsberechtigte Person (``with_guardian``). Unter „Ich“ für
    ein neues Kind ohne erziehungsberechtigte Person (das ist der Benutzer), dann nur Minderjährige (``only_minor``)."""

    first_name = forms.CharField(
        label="Vorname", max_length=100, widget=forms.TextInput(attrs={"autocomplete": "given-name"})
    )
    last_name = forms.CharField(
        label="Nachname", max_length=100, widget=forms.TextInput(attrs={"autocomplete": "family-name"})
    )
    birth_date = forms.DateField(
        label="Geburtsdatum", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    gender = forms.ChoiceField(
        label="Geschlecht (optional)", required=False, choices=[("", "keine Angabe"), *Gender.choices]
    )
    street = forms.CharField(
        label="Straße und Hausnummer", max_length=200, widget=forms.TextInput(attrs={"autocomplete": "street-address"})
    )
    postal_code = forms.CharField(
        label="Postleitzahl", max_length=10, widget=forms.TextInput(attrs={"autocomplete": "postal-code"})
    )
    city = forms.CharField(
        label="Ort", max_length=100, widget=forms.TextInput(attrs={"autocomplete": "address-level2"})
    )
    country = forms.CharField(label="Land (optional)", max_length=100, required=False)
    email = forms.EmailField(
        label="E-Mail",
        required=False,
        help_text="Hierhin schicken wir den Link zum Bestätigen. Bei Minderjährigen optional.",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    phone = forms.CharField(
        label="Telefon (optional)", max_length=50, required=False, widget=forms.TextInput(attrs={"autocomplete": "tel"})
    )
    guardian_first_name = forms.CharField(label="Vorname", max_length=100, required=False)
    guardian_last_name = forms.CharField(label="Nachname", max_length=100, required=False)
    guardian_email = forms.EmailField(
        label="E-Mail",
        required=False,
        help_text="Bei Minderjährigen schicken wir alles an diese Adresse.",
    )
    guardian_phone = forms.CharField(label="Telefon (optional)", max_length=50, required=False)

    GUARDIAN = ("guardian_first_name", "guardian_last_name", "guardian_email", "guardian_phone")

    def __init__(self, *args: Any, with_guardian: bool = True, only_minor: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.with_guardian = with_guardian
        self.only_minor = only_minor
        if not with_guardian:
            for name in self.GUARDIAN:
                del self.fields[name]
            self.fields["email"].label = "E-Mail (optional)"
            self.fields["email"].help_text = ""

    def guardian_fields(self) -> list[forms.BoundField]:
        return [self[name] for name in self.GUARDIAN if name in self.fields]

    def person_fields(self) -> list[forms.BoundField]:
        return [self[name] for name in self.fields if name not in self.GUARDIAN]

    def clean_birth_date(self) -> Any:
        value = self.cleaned_data["birth_date"]
        if value > timezone.localdate():
            raise ValidationError(services.BIRTH_DATE_FUTURE)
        return value

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        born = cleaned.get("birth_date")
        if born is None:
            return cleaned
        minor = services.is_minor_born(born)
        if self.only_minor and not minor:
            self.add_error("birth_date", services.NEW_PERSON_ADULT)
        if not self.with_guardian:
            return cleaned
        if minor:
            for name in ("guardian_first_name", "guardian_last_name", "guardian_email"):
                if not cleaned.get(name) and name not in self.errors:
                    self.add_error(name, "Bei Minderjährigen ist das nötig.")
        elif not cleaned.get("email") and "email" not in self.errors:
            self.add_error("email", services.EMAIL_MISSING)
        return cleaned

    def values(self) -> tuple[dict[str, Any], dict[str, str] | None]:
        """Angaben zur Person (Geburtsdatum als ISO-Text, für die Sitzung) und die erziehungsberechtigte Person (nur
        bei Minderjährigen)."""
        data = self.cleaned_data
        applicant = {name: data.get(name) or "" for name in services.APPLICANT_FIELDS}
        applicant["birth_date"] = data["birth_date"].isoformat()
        guardian = None
        if self.with_guardian and services.is_minor_born(data["birth_date"]):
            guardian = {name: data.get(f"guardian_{name}") or "" for name in services.GUARDIAN_FIELDS}
        return applicant, guardian

    @staticmethod
    def initial_from(applicant: dict[str, Any] | None, guardian: dict[str, str] | None) -> dict[str, Any]:
        initial = dict(applicant or {})
        for name, value in (guardian or {}).items():
            initial[f"guardian_{name}"] = value
        return initial


class MembershipsForm(forms.Form):
    """Vereinstarif (nur ohne laufende Vereinsmitgliedschaft, dann Pflicht) und je angebotener Abteilung „Nicht
    beantragen“ oder ein passender Tarif."""

    def __init__(
        self,
        *args: Any,
        club_tariffs: list[Tariff] | None,
        departments: list[tuple[Department, list[Tariff]]],
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.with_club = club_tariffs is not None
        self.departments = departments
        if club_tariffs is not None:
            self.fields["club_tariff"] = forms.ChoiceField(
                label="Verein",
                choices=[(str(item.pk), tariff_label(item)) for item in club_tariffs],
                widget=forms.RadioSelect,
                error_messages={"required": "Wähl bitte einen Vereinstarif.", "invalid_choice": services.TARIFF_UNFIT},
            )
        for department, items in departments:
            self.fields[f"department_{department.pk}"] = forms.ChoiceField(
                label=department.name,
                required=False,
                choices=[("", NOT_CHOSEN), *((str(item.pk), tariff_label(item)) for item in items)],
                widget=forms.RadioSelect,
                error_messages={"invalid_choice": services.TARIFF_UNFIT},
            )

    def department_fields(self) -> list[forms.BoundField]:
        return [self[f"department_{department.pk}"] for department, _ in self.departments]

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if not self.with_club and not any(cleaned.get(f"department_{d.pk}") for d, _ in self.departments):
            raise ValidationError(services.NO_DEPARTMENT_CHOSEN)
        return cleaned

    def values(self) -> tuple[int | None, dict[str, int]]:
        data = self.cleaned_data
        club = int(data["club_tariff"]) if data.get("club_tariff") else None
        chosen = {
            str(department.pk): int(data[f"department_{department.pk}"])
            for department, _ in self.departments
            if data.get(f"department_{department.pk}")
        }
        return club, chosen

    @staticmethod
    def initial_from(club: int | None, departments: dict[str, int]) -> dict[str, Any]:
        initial: dict[str, Any] = {f"department_{key}": str(value) for key, value in departments.items()}
        if club is not None:
            initial["club_tariff"] = str(club)
        return initial


class ConsentsForm(forms.Form):
    """Je Einwilligungs-Vorlage „Ich willige ein“ oder „Ich willige nicht ein“ (Pflicht); verdeckt die angezeigte
    Version (``version_<Vorlage>``), damit ``services.prepare`` eine inzwischen geänderte erkennt."""

    def __init__(self, *args: Any, templates: list[tuple[Template, TemplateVersion]], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.templates = templates
        for template, version in templates:
            self.fields[f"version_{template.pk}"] = forms.IntegerField(
                required=False, widget=forms.HiddenInput, initial=version.pk
            )
            self.fields[f"consent_{template.pk}"] = forms.ChoiceField(
                label=template.name,
                choices=[(YES, "Ich willige ein"), (NO, "Ich willige nicht ein")],
                widget=forms.RadioSelect,
                error_messages={"required": "Bitte wähl eine Antwort."},
            )

    def rows(self) -> list[tuple[Template, TemplateVersion, forms.BoundField]]:
        return [(template, version, self[f"consent_{template.pk}"]) for template, version in self.templates]

    def values(self) -> dict[str, bool]:
        return {str(template.pk): self.cleaned_data[f"consent_{template.pk}"] == YES for template, _ in self.templates}

    def shown_versions(self) -> dict[str, int]:
        """Angezeigte Versionen je Vorlage (ohne Angabe im Formular die aktuelle)."""
        return {
            str(template.pk): self.cleaned_data.get(f"version_{template.pk}") or version.pk
            for template, version in self.templates
        }

    @staticmethod
    def initial_from(answers: dict[str, bool]) -> dict[str, str]:
        return {f"consent_{key}": YES if value else NO for key, value in answers.items()}


class MandateForm(forms.Form):
    account_holder = forms.CharField(
        label="Kontoinhaber", max_length=200, widget=forms.TextInput(attrs={"autocomplete": "name"})
    )
    iban = forms.CharField(
        label="IBAN",
        max_length=50,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false", "inputmode": "text"}),
    )
    bic = forms.CharField(
        label="BIC (optional)",
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )
    agreed = forms.BooleanField(
        label="Ich erteile das SEPA-Mandat mit dem oben stehenden Text.",
        error_messages={"required": services.MANDATE_NOT_AGREED},
    )
    # Prüfsumme des angezeigten Mandatstexts (``services.mandate_text_hash``)
    text_hash = forms.CharField(required=False, widget=forms.HiddenInput, max_length=64)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["text_hash"].initial = services.mandate_text_hash()

    def shown_hash(self) -> str:
        return self.cleaned_data.get("text_hash") or services.mandate_text_hash()

    def clean_iban(self) -> str:
        return normalize_iban(self.cleaned_data["iban"])

    def clean_bic(self) -> str:
        return normalize_bic(self.cleaned_data["bic"])


class SummaryForm(forms.Form):
    """Bestätigung der Kündigungsregeln und der Datenschutzerklärung; öffentlich mit Honeypot ``website``."""

    terms_accepted = forms.BooleanField(
        label="Ich habe die Kündigungsregeln und die Datenschutzerklärung gelesen und bin einverstanden.",
        error_messages={"required": services.TERMS_NOT_ACCEPTED},
    )
    website = forms.CharField(
        label="Website (bitte leer lassen)",
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )

    def __init__(self, *args: Any, honeypot: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not honeypot:
            del self.fields["website"]

    @property
    def is_spam(self) -> bool:
        return bool((self.data.get("website") or "").strip())


NEW = "new"


class WhomForm(forms.Form):
    """Unter „Ich“: für wen der Antrag ist – eigene oder vertretene Person oder ein neues Kind."""

    whom = forms.ChoiceField(
        label="Für wen stellst du den Antrag?",
        widget=forms.RadioSelect,
        error_messages={"required": "Wähl bitte, für wen der Antrag ist."},
    )

    def __init__(self, *args: Any, persons: list[Person], own: Person, with_new: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(person.pk), "für mich" if person.pk == own.pk else person.display_name) for person in persons]
        if with_new:
            choices.append((NEW, "für ein minderjähriges Kind, das noch nicht im Verein ist"))
        self.fields["whom"].choices = choices  # type: ignore[attr-defined]
