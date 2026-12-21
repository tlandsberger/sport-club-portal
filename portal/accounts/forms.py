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
