"""Formulare der Personenverwaltung, der Abteilungsfelder und von „Meine Daten“. Prüfungen mit fachlicher Bedeutung
(Überschneidungen, Rechte) liegen in den Services bzw. ``rights.py``."""

from __future__ import annotations

from typing import Any

from django import forms

from portal.club.models import Department

from .models import FieldDefinition, FieldType, Person, RoleKind

DATE_WIDGET = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class PersonForm(forms.ModelForm):
    """Rumpf- und Kontaktdaten (nur der Verein)."""

    layout = (
        ("first_name", "last_name"),
        ("birth_date", "gender"),
        ("postal_code", "city"),
        ("email", "phone"),
    )

    class Meta:
        model = Person
        fields = (*Person.CORE_FIELDS, *Person.CONTACT_FIELDS)
        widgets = {"birth_date": DATE_WIDGET}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True


class ContactForm(forms.ModelForm):
    """Kontaktdaten: die Person selbst, ihre Vertreter und der Verein."""

    layout = (("postal_code", "city"), ("email", "phone"))

    class Meta:
        model = Person
        fields = Person.CONTACT_FIELDS


class ClubJoinForm(forms.Form):
    joined_on = forms.DateField(label="Eintritt", widget=DATE_WIDGET)
    member_number = forms.CharField(label="Mitgliedsnummer", required=False, max_length=50)
    layout = (("joined_on", "member_number"),)


class LeaveForm(forms.Form):
    left_on = forms.DateField(label="Austritt", widget=DATE_WIDGET)


class MemberNumberForm(forms.Form):
    member_number = forms.CharField(label="Mitgliedsnummer", required=False, max_length=50)


class DepartmentJoinForm(forms.Form):
    """Abteilungseintritt; im Einspartenverein ohne Auswahl der Abteilung."""

    department = forms.ModelChoiceField(label="Abteilung", queryset=Department.objects.none())
    joined_on = forms.DateField(label="Eintritt", widget=DATE_WIDGET)

    def __init__(self, *args: Any, single: Department | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.single = single
        if single is not None:
            del self.fields["department"]
        else:
            self.fields["department"].queryset = Department.objects.filter(is_active=True)  # type: ignore[attr-defined]

    def chosen_department(self) -> Department:
        return self.single or self.cleaned_data["department"]


def role_choice_value(kind: RoleKind, department: Department | None) -> str:
    return f"{kind.value}:{department.pk if department else ''}"


class RoleForm(forms.Form):
    """Auswahl nur aus den Rollen, die der Benutzer vergeben darf (``rights.assignable_roles``)."""

    role = forms.ChoiceField(label="Rolle", widget=forms.RadioSelect)
    allows_self_approval = forms.BooleanField(
        label="Darf eigene Abrechnungen und Nachweise freigeben",
        help_text="Nur für Abteilungsleiter. Eigene Freigaben bekommen einen Protokollvermerk.",
        required=False,
    )

    def __init__(
        self, *args: Any, options: list[tuple[RoleKind, Department | None]], multi: bool, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.options = {role_choice_value(kind, department): (kind, department) for kind, department in options}
        self.fields["role"].choices = [  # type: ignore[attr-defined]
            (value, self._label(kind, department, multi)) for value, (kind, department) in self.options.items()
        ]
        if not any(kind == RoleKind.DEPARTMENT_HEAD for kind, _ in options):
            del self.fields["allows_self_approval"]

    @staticmethod
    def _label(kind: RoleKind, department: Department | None, multi: bool) -> str:
        if department is not None:
            return f"{kind.label} ({department})" if multi else str(kind.label)
        if kind == RoleKind.TRAINER:
            return f"{kind.label} (Verein)"
        return str(kind.label)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        value = cleaned.get("role")
        if value:
            kind, department = self.options[value]
            cleaned["kind"], cleaned["department"] = kind, department
            if cleaned.get("allows_self_approval") and kind != RoleKind.DEPARTMENT_HEAD:
                self.add_error("allows_self_approval", "Eigene Freigaben gibt es nur bei der Rolle Abteilungsleiter.")
        return cleaned


class RepresentationForm(forms.Form):
    representative = forms.ModelChoiceField(
        label="Vertreter", queryset=Person.objects.none(), help_text="Die Person, die vertritt (z. B. ein Elternteil)."
    )

    def __init__(self, *args: Any, candidates: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["representative"].queryset = candidates  # type: ignore[attr-defined]


class InviteForm(forms.Form):
    email = forms.EmailField(label="E-Mail-Adresse")


class FieldDefinitionForm(forms.ModelForm):
    layout = (("type", "unit"), ("required", "self_editable"))

    class Meta:
        model = FieldDefinition
        fields = ("label", "type", "unit", "required", "self_editable", "is_active")
        help_texts = {
            "unit": "Nur bei Zahlen, z. B. „kg“.",
            "self_editable": "Die Person selbst und ihre Vertreter dürfen den Wert unter „Meine Daten“ ändern.",
            "type": "Auswahlwerte legst du nach dem Speichern fest.",
        }

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if cleaned.get("type") != FieldType.NUMBER:
            cleaned["unit"] = ""
        return cleaned


class OptionForm(forms.Form):
    label = forms.CharField(label="Bezeichnung", max_length=100)
