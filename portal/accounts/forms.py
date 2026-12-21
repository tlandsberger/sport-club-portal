from __future__ import annotations

from typing import Any

from allauth.core import context
from allauth.mfa.webauthn.forms import AddWebAuthnForm
from django import forms

from . import passkeys


class EmailChangeForm(forms.Form):
    """Neue E-Mail-Adresse; gilt erst nach Bestätigung über den Link an die neue Adresse."""

    email = forms.EmailField(label="Neue E-Mail-Adresse")
    sync_person = forms.BooleanField(
        label="In die Kontaktdaten der Person übernehmen",
        help_text="Sobald die neue Adresse bestätigt ist.",
        required=False,
        initial=True,
    )

    def clean_email(self) -> str:
        email: str = self.cleaned_data["email"].strip().lower()
        return email


class PasskeyAddForm(AddWebAuthnForm):
    """„Passkey hinzufügen“ ohne Namensfeld: Der Name kommt vom Passwortmanager bzw. Gerät und lässt sich gleich
    danach überschreiben."""

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean()
        credential = cleaned.get("credential")
        if credential and not self.errors:
            request = context.request
            cleaned["name"] = passkeys.suggest_name(
                passkeys.provider_name(passkeys.aaguid_of(credential)),
                request.META.get("HTTP_USER_AGENT", "") if request else "",
                passkeys.taken_names(self.user),
            )
        return cleaned


class SetupCodeForm(forms.Form):
    """Code-Schritt von „Portal einrichten“."""

    code = forms.CharField(
        label="Einrichtungscode",
        max_length=40,
        help_text="Steht im Log des Portals (z. B. mit „docker logs“), Format XXXX-XXXX-XXXX.",
        widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "characters", "spellcheck": "false"}),
    )


class InitialSetupForm(forms.Form):
    """Daten-Schritt von „Portal einrichten“: Verein und die eigene Person."""

    club_name = forms.CharField(label="Name des Vereins", max_length=200)
    club_short_name = forms.CharField(label="Kurzname", max_length=50, help_text="Erscheint, wo wenig Platz ist.")
    first_name = forms.CharField(label="Vorname", max_length=100)
    last_name = forms.CharField(label="Nachname", max_length=100)
    email = forms.EmailField(label="E-Mail", help_text="Damit meldest du dich an.")
