from typing import Any

from django import forms
from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import PortalAdmin, ReadOnlyAdmin

from . import catalog
from .models import ConsentRecord, Declaration, Proof, ProofReview, Template, TemplateVersion, TrainerActivity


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


def _deletable_by_cascade_only(request: HttpRequest, prefix: str) -> bool:
    """Nie auf den eigenen Seiten des Modells. Beim Löschen einer Person fragt Django dieselbe Methode; dort bleibt es
    erlaubt, sonst ließe sich die Person nicht mehr löschen (Antworten hängen per CASCADE an ihr)."""
    match = request.resolver_match
    return not (match is None or (match.url_name or "").startswith(prefix))


class ProofReviewInline(admin.TabularInline):
    model = ProofReview
    extra = 0
    can_delete = False
    fields = ("reviewer_name", "reviewed_at", "self_review")
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(Proof)
class ProofAdmin(ReadOnlyAdmin):
    """Nur ansehen: Nachweise entstehen und ändern sich nur im Portal (``proofs``). Die Datei steht hier nicht, sie
    gibt es nur über die Seite des Nachweises mit Rechteprüfung."""

    list_display = ("person", "version", "status", "issued_on", "valid_until", "submitted_at")
    list_filter = ("status",)
    search_fields = ("person__first_name", "person__last_name", "version__template__name")
    fields = (
        "person",
        "version",
        "issued_on",
        "valid_until",
        "filename",
        "status",
        "submitted_at",
        "submitted_by_name",
        "reject_reason",
        "rejected_at",
        "police_seen_on",
    )
    readonly_fields = fields
    inlines = [ProofReviewInline]

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return _deletable_by_cascade_only(request, "compliance_proof") and super().has_delete_permission(request, obj)


@admin.register(ProofReview)
class ProofReviewAdmin(ReadOnlyAdmin):
    """Nur ansehen: Prüfungen entstehen nur im Portal (``proofs``)."""

    list_display = ("proof", "reviewer_name", "reviewed_at", "self_review")
    search_fields = ("proof__person__first_name", "proof__person__last_name", "reviewer_name")
    readonly_fields = ("proof", "reviewer", "reviewer_name", "reviewed_at", "self_review")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return _deletable_by_cascade_only(request, "compliance_proofreview") and super().has_delete_permission(
            request, obj
        )


@admin.register(ConsentRecord)
class ConsentRecordAdmin(ReadOnlyAdmin):
    """Nur ansehen: Einwilligungen entstehen nur im Portal (``consents``) und ändern sich nie."""

    list_display = ("person", "version", "granted", "channel", "recorded_at")
    list_filter = ("granted", "channel")
    search_fields = ("person__first_name", "person__last_name", "version__template__name")
    readonly_fields = (
        "person",
        "version",
        "granted",
        "withdrawal",
        "recorded_at",
        "recorded_by",
        "recorded_by_name",
        "channel",
        "guardian_name",
    )

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return _deletable_by_cascade_only(request, "compliance_consentrecord") and super().has_delete_permission(
            request, obj
        )
