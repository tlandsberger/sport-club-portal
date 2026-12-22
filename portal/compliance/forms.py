from __future__ import annotations

from typing import Any

from django import forms

from portal.club.models import Department

from .models import MAX_REMINDER_DAYS, Audience, Cycle, Feature, Kind, Template

KINDS = [(kind.value, kind.label) for kind in (Kind.DECLARATION, Kind.CONSENT, Kind.PROOF)]


class TemplateForm(forms.Form):
    """Vorlage anlegen und bearbeiten. Beim Bearbeiten steht die Art fest und es erscheinen nur ihre Felder; die
    Regeln prüft ``catalog``."""

    kind = forms.ChoiceField(label="Art", choices=KINDS)
    name = forms.CharField(label="Name", max_length=120)
    audience = forms.MultipleChoiceField(
        label="Zielgruppe",
        choices=Audience.choices,
        widget=forms.CheckboxSelectMultiple,
        required=False,
        help_text="Nur für Einwilligungen. Erklärungen und Nachweise fragen die Übungsleiter.",
    )
    cycle = forms.ChoiceField(label="Turnus", choices=Cycle.choices, help_text="Nur für Erklärungen.", required=False)
    validity_months = forms.IntegerField(
        label="Gültigkeit in Monaten",
        min_value=1,
        max_value=600,
        required=False,
        help_text="Nur für Nachweise. Leer: unbefristet.",
    )
    allows_attachment = forms.BooleanField(label="Anhang erlaubt", required=False, help_text="Nur für Nachweise.")
    four_eyes = forms.BooleanField(
        label="Vier-Augen-Prinzip",
        required=False,
        help_text="Nur für Nachweise: Zwei verschiedene Personen prüfen.",
    )
    feature = forms.ChoiceField(
        label="Merkmal",
        required=False,
        help_text="Höchstens eine aktive Vorlage je Merkmal. Ein Führungszeugnis hat nie einen Anhang.",
    )
    reminder_days = forms.IntegerField(
        label="Erinnerungsvorlauf in Tagen", min_value=0, max_value=MAX_REMINDER_DAYS, initial=30
    )
    is_active = forms.BooleanField(label="Aktiv", required=False, initial=True)

    ONLY = {
        "audience": Kind.CONSENT,
        "cycle": Kind.DECLARATION,
        "validity_months": Kind.PROOF,
        "allows_attachment": Kind.PROOF,
        "four_eyes": Kind.PROOF,
    }

    def __init__(
        self,
        *args: Any,
        department: Department | None,
        template: Template | None = None,
        in_use: bool = False,
        **kwargs: Any,
    ) -> None:
        if template is not None:
            initial = {name: getattr(template, name) for name in self.base_fields if name != "kind"}
            kwargs["initial"] = initial
        super().__init__(*args, **kwargs)
        features = [Feature.NONE, Feature.TRAINER_ALLOWANCE]
        if department is None:
            features.insert(1, Feature.POLICE_CERTIFICATE)
        self.fields["feature"].choices = [(item.value, item.label) for item in features]  # type: ignore[attr-defined]
        audiences = [item for item in Audience if department is None or item != Audience.CLUB_MEMBERS]
        self.fields["audience"].choices = [(item.value, item.label) for item in audiences]  # type: ignore[attr-defined]
        if template is not None:
            del self.fields["kind"]
            for name, kind in self.ONLY.items():
                if template.kind != kind:
                    del self.fields[name]
            if template.kind == Kind.CONSENT:
                del self.fields["feature"]  # Merkmale gibt es nur bei Erklärungen und Nachweisen
                self.fields["audience"].required = True
                self.fields["audience"].help_text = ""
            if in_use:  # auf die Vorlage wurde schon geantwortet
                # Deaktivierte Felder behalten den gespeicherten Wert (``catalog.update_template``).
                for name in ("feature", "cycle"):
                    if name in self.fields:
                        self.fields[name].disabled = True
                        self.fields[name].help_text = "Nach der ersten Antwort nicht mehr änderbar."

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("kind") == Kind.CONSENT and not data.get("audience") and "audience" not in self.errors:
            self.add_error("audience", "Wähle eine Zielgruppe.")
        return data


class PaperForm(forms.Form):
    given_on = forms.DateField(
        label="Unterschrieben am", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )


class ConsentPaperForm(PaperForm):
    """Einwilligung oder Widerruf auf Papier; ``retired``: nicht mehr abgefragt, nur noch widerrufen."""

    granted = forms.ChoiceField(
        label="Entscheidung",
        choices=[("1", "Ja, eingewilligt"), ("0", "Nein, abgelehnt oder widerrufen")],
        widget=forms.RadioSelect,
    )

    def __init__(self, *args: Any, retired: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if retired:
            self.fields["granted"].choices = [("0", "Nein, widerrufen")]  # type: ignore[attr-defined]


class VersionForm(forms.Form):
    text = forms.CharField(label="Text", widget=forms.Textarea(attrs={"rows": 12}))
    content_changed = forms.BooleanField(label="Inhalt geändert – alle müssen neu antworten", required=False)

    def __init__(self, *args: Any, ask_change: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not ask_change:
            del self.fields["content_changed"]


def _date_field(label: str) -> forms.DateField:
    return forms.DateField(label=label, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))


class ProofForm(forms.Form):
    """Nachweis einreichen oder direkt erfassen. Die Datei prüft ``proofs`` (auch wenn keine erlaubt ist); beim
    Führungszeugnis gibt es kein Dateifeld."""

    issued_on = _date_field("Ausgestellt am")
    attachment = forms.FileField(
        label="Datei",
        required=False,
        help_text="PDF, JPG oder PNG, höchstens 10 MB.",
        widget=forms.ClearableFileInput(),
    )
    seen_on = _date_field("Eingesehen am")
    no_entry = forms.BooleanField(label="Kein einschlägiger Eintrag")

    def __init__(self, *args: Any, template: Template, record: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        police = template.feature == Feature.POLICE_CERTIFICATE
        if police or not template.allows_attachment:
            del self.fields["attachment"]
        if not (police and record):
            del self.fields["seen_on"], self.fields["no_entry"]


class AcceptForm(forms.Form):
    """Annahme; beim Führungszeugnis mit dem Vermerk."""

    seen_on = _date_field("Eingesehen am")
    no_entry = forms.BooleanField(label="Kein einschlägiger Eintrag")

    def __init__(self, *args: Any, police: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not police:
            del self.fields["seen_on"], self.fields["no_entry"]


class RejectForm(forms.Form):
    reason = forms.CharField(label="Begründung", max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))
