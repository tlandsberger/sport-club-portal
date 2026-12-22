from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import ReadOnlyAdmin, ReadOnlyInline

from .models import Claim, ClaimLine, HourlyRate


@admin.register(HourlyRate)
class HourlyRateAdmin(ReadOnlyAdmin):
    """Nur lesend: Sätze pflegen nur Leiter im Portal, Administratoren nie (Spec 5.1)."""

    list_display = ("person", "function", "valid_from", "amount", "created_at")
    list_filter = ("function__department",)
    search_fields = ("person__first_name", "person__last_name", "function__name")
    readonly_fields = ("person", "function", "valid_from", "amount", "created_at", "created_by")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class ClaimLineInline(ReadOnlyInline):
    model = ClaimLine
    fields = ("starts_at", "ends_at", "event_title", "function_name", "minutes", "rate", "amount")
    readonly_fields = fields


@admin.register(Claim)
class ClaimAdmin(ReadOnlyAdmin):
    """Nur lesend: Einreichen, Freigeben und Zurückgeben laufen über die Services im Portal (Spec 5.3), nie über die
    technische Verwaltung."""

    list_display = ("person", "department", "month", "status", "total_minutes", "total_amount", "is_late")
    list_filter = ("status", "department", "is_late")
    search_fields = ("person__first_name", "person__last_name")
    readonly_fields = (
        "person",
        "department",
        "month",
        "status",
        "submitted_at",
        "submitted_by_name",
        "submitted_as",
        "is_late",
        "decided_at",
        "decided_by_name",
        "self_approved",
        "feedback",
        "corrected_from",
        "total_minutes",
        "total_amount",
    )
    exclude = ("submitted_by", "decided_by")
    inlines = (ClaimLineInline,)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
