from typing import Any

from django import forms
from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import PortalAdmin, ReadOnlyAdmin

from . import catalog
from .models import Declaration, Template, TemplateVersion, TrainerActivity


class TemplateAdminForm(forms.ModelForm):
    """Prüft die Regeln aus ``catalog`` (z. B. höchstens eine aktive Vorlage je Merkmal und Veranstalter)."""

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        try:
            catalog.check_change(self.instance, data)
        except catalog.CatalogError as problem:
            raise forms.ValidationError(str(problem)) from None
        return data


@admin.register(Template)
class TemplateAdmin(PortalAdmin):
    """Nur Name und „aktiv“ sind korrigierbar; alle Regeln laufen über die Seite „Vorlagen“ (``catalog``)."""

    form = TemplateAdminForm
    allow_add = False
    list_display = ("name", "kind", "department", "feature", "is_active")
    list_filter = ("kind", "department", "is_active")
    search_fields = ("name",)
    readonly_fields = (
        "department",
        "kind",
        "audience",
        "feature",
        "cycle",
        "validity_months",
        "allows_attachment",
        "four_eyes",
        "reminder_days",
        "last_version_number",
        "created_at",
    )

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(TemplateVersion)
class TemplateVersionAdmin(ReadOnlyAdmin):
    """Nur lesend: Beantwortete Versionen ändern sich nie (``catalog``)."""

    list_display = ("template", "number", "content_changed", "created_at")
    search_fields = ("template__name",)
    readonly_fields = ("template", "number", "text", "content_changed", "created_at", "created_by")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(TrainerActivity)
class TrainerActivityAdmin(ReadOnlyAdmin):
    """Nur lesend: Den Tag hält der Tagesjob fest (``audience``)."""

    list_display = ("person", "last_active_on")
    search_fields = ("person__first_name", "person__last_name")
    readonly_fields = ("person", "last_active_on")


@admin.register(Declaration)
class DeclarationAdmin(ReadOnlyAdmin):
    """Nur ansehen: Abgaben entstehen im Portal, ändern sich nie und werden nur dort gelöscht (``declarations``)."""

    list_display = ("person", "version", "year", "channel", "given_at")
    list_filter = ("channel", "year")
    search_fields = ("person__first_name", "person__last_name", "version__template__name")
    readonly_fields = (
        "person",
        "version",
        "year",
        "given_at",
        "given_by",
        "given_by_name",
        "channel",
        "recorded_by_name",
    )

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Nie auf den Seiten der Erklärungen. Beim Löschen einer Person fragt Django dieselbe Methode; dort bleibt es
        erlaubt, sonst ließe sich die Person nicht mehr löschen (Antworten hängen per CASCADE an ihr)."""
        match = request.resolver_match
        if match is None or (match.url_name or "").startswith("compliance_declaration_"):
            return False
        return super().has_delete_permission(request, obj)
