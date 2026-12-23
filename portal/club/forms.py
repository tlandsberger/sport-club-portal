from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django import forms
from django.core.validators import RegexValidator

from portal.core import secret_key

from . import branding
from .images import normalize_upload
from .models import Club, Department, MailSecurity, MailSettings, Pictogram
from .services import deactivation_error

IMAGE_ACCEPT = "image/png,image/jpeg,image/webp"
IMAGE_HELP = "PNG, JPEG oder WebP, höchstens 5 MB. Das Portal speichert das Bild neu als PNG."
color_validator = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Bitte eine Farbe im Format #rrggbb angeben, z. B. #1d4ed8.")


def image_field(label: str, *, required: bool = False, help_text: str = IMAGE_HELP) -> forms.FileField:
    return forms.FileField(
        label=label,
        required=required,
        help_text=help_text,
        widget=forms.FileInput(attrs={"accept": IMAGE_ACCEPT}),
    )


class ClubGeneralForm(forms.ModelForm):
    """Name, Kurzname und Texte des Vereins."""

    layout = (("name", "short_name"), ("contact_email", "place"), ("privacy_url", "imprint_url"))

    class Meta:
        model = Club
        fields = (
            "name",
            "short_name",
            "welcome_text",
            "contact_email",
            "place",
            "website_url",
            "privacy_url",
            "imprint_url",
            "mail_sender_name",
            "mail_footer",
            "guest_privacy_text",
        )
        widgets = {
            "welcome_text": forms.Textarea(attrs={"rows": 4}),
            "mail_footer": forms.Textarea(attrs={"rows": 3}),
            "guest_privacy_text": forms.Textarea(attrs={"rows": 6}),
        }
        help_texts = {
            "short_name": "Für das App-Symbol auf dem Startbildschirm.",
            "welcome_text": "Steht auf der Startseite über den Kacheln.",
            "place": "Ort für Dokumente wie das Abrechnungs-PDF.",
            "mail_sender_name": "Ohne Angabe gilt der Vereinsname.",
            "mail_footer": "Ohne Angabe stehen Name und Kontakt-E-Mail des Vereins unter jeder Mail.",
            "guest_privacy_text": "Steht auf der öffentlichen Anmeldeseite für Gäste; wer sich "
            "anmeldet, stimmt ihm zu. Ohne Text lässt sich der Anmeldelink nicht nutzen.",
        }

    def __init__(self, *args: Any, read_only: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if read_only:
            for field in self.fields.values():
                field.disabled = True


THOUSANDS = re.compile(r"^\d{1,3}(\.\d{3})+$")


class EuroField(forms.DecimalField):
    """Betrag in deutscher Schreibweise, auch mit Tausenderpunkt („3.000,00“, „3.000“)."""

    def to_python(self, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip().replace(" ", "").removesuffix("€")
            if "," in text or THOUSANDS.match(text):
                text = text.replace(".", "")
            value = text
        return super().to_python(value)


class ClubBillingForm(forms.ModelForm):
    """Abrechnung: Frist und Freibetrag (Vereinsadministrator und Vereinsleiter, Spec 5.5)."""

    layout = (("billing_deadline_day", "billing_deadline_months"),)

    tax_free_allowance = EuroField(
        label="Freibetrag (€ im Jahr)",
        required=False,
        max_digits=9,
        decimal_places=2,
        min_value=Decimal("0.01"),
        localize=True,
        help_text="Unter „Meine Abrechnung“ steht dann, wie viel im Kalenderjahr bisher abgerechnet ist. "
        "Leer: keine Anzeige.",
    )

    class Meta:
        model = Club
        fields = ("billing_deadline_day", "billing_deadline_months", "tax_free_allowance")
        help_texts = {
            "billing_deadline_day": "Tag 1 bis 28, z. B. 5.",
            "billing_deadline_months": "1 bis 12. Bei Tag 5 und 3 Folgemonaten endet die Frist für Januar am 5. April. "
            "Beide leer: keine Frist.",
        }

    def __init__(self, *args: Any, read_only: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if read_only:
            for field in self.fields.values():
                field.disabled = True

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        day, months = data.get("billing_deadline_day"), data.get("billing_deadline_months")
        invalid = self.has_error("billing_deadline_day") or self.has_error("billing_deadline_months")
        if (day is None) != (months is None) and not invalid:
            raise forms.ValidationError("Gib für die Frist Tag und Folgemonate an oder lass beide leer.")
        return data


class BrandingForm(forms.Form):
    """Logos, Piktogramm und Farben (hell/dunkel) für Verein oder Abteilung. Farbfelder heißen ``<modus>-<rolle>``,
    z. B. ``light-primary``; leer heißt: nicht gesetzt (Standard bzw. Wert des Vereins)."""

    logo_light = image_field("Logo für helle Flächen")
    remove_logo_light = forms.BooleanField(label="Logo für helle Flächen entfernen", required=False)
    logo_dark = image_field("Logo für dunkle Flächen", help_text="Optional; ohne Angabe gilt das helle Logo.")
    remove_logo_dark = forms.BooleanField(label="Logo für dunkle Flächen entfernen", required=False)
    pictogram = forms.ModelChoiceField(
        label="Piktogramm", queryset=Pictogram.objects.all(), required=False, empty_label="kein Piktogramm"
    )

    def __init__(self, *args: Any, placeholders: dict[str, dict[str, str]] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        placeholders = placeholders or branding.DEFAULT_COLORS
        for mode in branding.MODES:
            for role in branding.COLOR_ROLES:
                default = placeholders.get(mode, {}).get(role, branding.DEFAULT_COLORS[mode][role])
                self.fields[f"{mode}-{role}"] = forms.CharField(
                    label=branding.ROLE_LABELS[role],
                    required=False,
                    max_length=7,
                    validators=[color_validator],
                    widget=forms.TextInput(
                        attrs={
                            "placeholder": default,
                            "data-color-role": role,
                            "data-default": default,
                            "autocomplete": "off",
                            "spellcheck": "false",
                        }
                    ),
                )

    def color_fields(self, mode: str) -> list[forms.BoundField]:
        return [self[f"{mode}-{role}"] for role in branding.COLOR_ROLES]

    def light_fields(self) -> list[forms.BoundField]:
        return self.color_fields("light")

    def dark_fields(self) -> list[forms.BoundField]:
        return self.color_fields("dark")

    def _clean_image(self, name: str, max_px: int = 1024) -> Any:
        upload = self.cleaned_data.get(name)
        return normalize_upload(upload, max_px=max_px) if upload else None

    def clean_logo_light(self) -> Any:
        return self._clean_image("logo_light")

    def clean_logo_dark(self) -> Any:
        return self._clean_image("logo_dark")

    def colors(self) -> dict[str, dict[str, str]]:
        result: dict[str, dict[str, str]] = {}
        for mode in branding.MODES:
            for role in branding.COLOR_ROLES:
                value = (self.cleaned_data.get(f"{mode}-{role}") or "").strip().lower()
                if value:
                    result.setdefault(mode, {})[role] = value
        return result

    @staticmethod
    def initial_for(owner: Any) -> dict[str, Any]:
        initial: dict[str, Any] = {"pictogram": owner.pictogram_id}
        for mode, values in branding.clean_colors(owner.colors).items():
            for role, value in values.items():
                initial[f"{mode}-{role}"] = value
        return initial


class ClubAppearanceForm(BrandingForm):
    app_icon = image_field(
        "App-Icon",
        help_text="Quadratisch, am besten 512 × 512 Pixel. Daraus entstehen Favicon und die Symbole der App.",
    )
    remove_app_icon = forms.BooleanField(label="App-Icon entfernen", required=False)
    allow_department_branding = forms.BooleanField(
        label="Abteilungen dürfen ein eigenes Erscheinungsbild verwenden",
        required=False,
        help_text="Ausgeschaltet gilt überall das Erscheinungsbild des Vereins; die Einstellungen der Abteilungen "
        "bleiben gespeichert.",
    )

    def clean_app_icon(self) -> Any:
        return self._clean_image("app_icon")


class DepartmentBrandingForm(BrandingForm):
    display_name = forms.CharField(
        label="Anzeigename",
        max_length=200,
        required=False,
        help_text="Name auf den Seiten und in den Mails der Abteilung; ohne Angabe „Verein – Abteilung“.",
    )

    field_order = ["display_name"]


class DepartmentForm(forms.ModelForm):
    layout = (("name", "short_name"),)

    class Meta:
        model = Department
        fields = ("name", "short_name", "is_active")
        help_texts = {"is_active": "Inaktive Abteilungen erscheinen nirgends zur Auswahl; ihre Daten bleiben."}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk is None:
            del self.fields["is_active"]

    def clean_is_active(self) -> bool:
        active: bool = self.cleaned_data["is_active"]
        # ``instance`` trägt hier noch den gespeicherten Stand.
        if self.instance.pk and self.instance.is_active and not active and (error := deactivation_error(self.instance)):
            raise forms.ValidationError(error)
        return active


class PictogramForm(forms.Form):
    name = forms.CharField(label="Name", max_length=100)
    image = image_field("Bild", required=True, help_text="PNG oder WebP mit transparentem Hintergrund, quadratisch.")

    def clean_name(self) -> str:
        name: str = self.cleaned_data["name"].strip()
        if Pictogram.objects.filter(name__iexact=name).exists():
            raise forms.ValidationError("Ein Piktogramm mit diesem Namen gibt es schon.")
        return name

    def clean_image(self) -> Any:
        return normalize_upload(self.cleaned_data["image"], max_px=512)


class MailSettingsForm(forms.Form):
    """Mail-Versand: Server, Verschlüsselung, Zugangsdaten und Absenderadresse. Das Passwort wird nie angezeigt."""

    host = forms.CharField(label="Server", max_length=255, widget=forms.TextInput(attrs={"autocomplete": "off"}))
    port = forms.IntegerField(label="Port", min_value=1, max_value=65535)
    security = forms.ChoiceField(label="Verschlüsselung", choices=MailSecurity.choices, widget=forms.RadioSelect)
    username = forms.CharField(
        label="Benutzername", max_length=255, required=False, widget=forms.TextInput(attrs={"autocomplete": "off"})
    )
    password = forms.CharField(
        label="Passwort",
        required=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
    )
    from_address = forms.EmailField(
        label="Absenderadresse", help_text="Von dieser Adresse gehen alle Mails des Portals raus."
    )

    def __init__(self, *args: Any, cfg: MailSettings, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        password = cfg.get_password()
        if password is None:
            help_text = "Das gespeicherte Passwort lässt sich nicht mehr lesen. Bitte gib es neu ein."
        elif password:
            help_text = "Leer lassen, um das gespeicherte Passwort zu behalten."
        else:
            help_text = ""
        self.fields["password"].help_text = help_text

    @staticmethod
    def initial_for(cfg: MailSettings) -> dict[str, Any]:
        return {name: getattr(cfg, name) for name in ("host", "port", "security", "username", "from_address")}


KEY_FILE_MAX_BYTES = 4096


class _BlankTextarea(forms.Textarea):
    """Zeigt nach einem Fehler den eingegebenen Wert nicht wieder an: Er kann ein Schlüssel sein."""

    def format_value(self, value: Any) -> None:
        return None


class SecretKeyImportForm(forms.Form):
    """Geheimschlüssel importieren: Datei aus dem Export hochladen oder den Schlüssel einfügen. Fehlermeldungen nennen
    den Wert nie; ein Zeilenumbruch am Ende wird entfernt (``secret_key.validate``)."""

    file = forms.FileField(
        label="Datei aus dem Export",
        required=False,
        widget=forms.FileInput(attrs={"accept": ".txt,text/plain"}),
    )
    key = forms.CharField(
        label="Oder Schlüssel einfügen",
        required=False,
        strip=False,
        widget=_BlankTextarea(attrs={"rows": 3, "autocomplete": "off", "spellcheck": "false"}),
    )

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        upload, text = data.get("file"), data.get("key") or ""
        if upload and text:
            raise forms.ValidationError("Lade eine Datei hoch oder füge den Schlüssel ein, nicht beides.")
        if not upload and not text:
            raise forms.ValidationError("Lade eine Datei hoch oder füge den Schlüssel ein.")
        if upload:
            if upload.size > KEY_FILE_MAX_BYTES:
                raise forms.ValidationError("Die Datei ist zu groß für einen Schlüssel.")
            try:
                text = upload.read().decode("utf-8-sig")  # BOM aus Windows-Editoren
            except UnicodeDecodeError:
                raise forms.ValidationError("Die Datei enthält keinen lesbaren Schlüssel.") from None
        try:
            data["value"] = secret_key.validate(text)
        except ValueError as error:
            raise forms.ValidationError(str(error)) from None
        return data
